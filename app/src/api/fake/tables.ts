// Выбор данных и дашборд по таблице в поддельном ядре (0.3.0): список таблиц, первые строки, права, предложение и сборка. Только для разработки и тестов.
import type {
  Agg, Analysis, BuildOptions, BuildPlan, Cell, Chart, Dashboard, Grain, ResultColumn, Source, Step, TableCard, TableRef, Tile,
} from "../types";
import type { CatTable } from "./data";
import { type PState, col, err, mkRes, mkStep, now, refreshStep, syncAnalysis } from "./engine";
import type { FakeCore } from "./index";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Подписи колонок для человека: служба берёт их из описаний, здесь несколько вручную. */
const LABELS: Record<string, string> = {
  paid_at: "Дата платежа", amount: "Сумма", share_pct: "Доля безналичных, %", branch: "Филиал", currency: "Валюта", method: "Способ оплаты", client_id: "Клиент",
  ordered_at: "Дата заказа", shipped_at: "Дата отгрузки", qty: "Количество", status: "Статус", created_at: "Дата создания", amount_kzt: "Сумма, ₸", region: "Регион",
};
export const labelOf = (c: string): string => LABELS[c] ?? c.replace(/_/g, " ");

export const hash = (s: string): number => { let h = 2166136261; for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619); return h >>> 0; };
const isKey = (n: string) => /(^|_)id$|^id$|код|номер|key$/i.test(n);
const isRate = (n: string) => /pct|share|rate|доля|процент|price|цена|avg|ставк/i.test(n);

/** Источник по номеру: все файлы проекта для окна один источник «local». */
export function srcFor(core: FakeCore, ps: PState, id: string, table?: string): Source | undefined {
  if (id !== "local") return ps.sources.find((x) => x.id === id);
  const files = ps.sources.filter((x) => x.kind === "file");
  return (table && files.find((f) => core.tablesOf(ps, f).some((x) => x.name === table))) || files[0];
}

/** Таблицы источника для выбора: все, с флагами. Совпадение по колонкам заполняет match. */
export function listTables(core: FakeCore, ps: PState, p: { source?: string; search?: string }): { tables: TableCard[]; problems: { source: string; error: ReturnType<typeof err> }[] } {
  const q = (p.search ?? "").trim().toLowerCase();
  const srcs = p.source ? ps.sources.filter((s) => s.id === p.source || (p.source === "local" && s.kind === "file")) : ps.sources;
  const out: TableCard[] = []; const problems: { source: string; error: ReturnType<typeof err> }[] = [];
  for (const s of srcs) {
    if (s.status === "unreachable" || s.status === "needs_password") { problems.push({ source: s.id, error: err("pg_network", "Сервер не отвечает по этому адресу", { hint: "Проверьте адрес и порт." }) }); continue; }
    const lz = core.lz.get(core.lzKey(ps.path, s.id));
    const chosen = core.chosen.get(core.lzKey(ps.path, s.id));
    for (const tb of core.tablesOf(ps, s)) {
      let match: string[] | undefined;
      if (q) {
        const byName = tb.name.toLowerCase().includes(q) || tb.comment.toLowerCase().includes(q);
        const cols = tb.cols.map((c) => c[0]).filter((c) => c.toLowerCase().includes(q) || labelOf(c).toLowerCase().includes(q));
        if (!byName && cols.length === 0) continue;
        if (cols.length) match = cols.slice(0, 4);
      }
      const st = lz?.get(tb.name)?.state ?? "yes";
      out.push({ name: tb.name, source: s.kind === "file" ? "local" : s.id, rows: tb.rows, comment: tb.comment, selected: chosen ? chosen.has(tb.name) : true, access: tb.access, learned: st, columns: tb.cols.length, ...(match ? { match } : {}) });
    }
  }
  return { tables: out, problems };
}

/** Значения по типу колонки: быстро и одинаково при каждом вызове. */
function cellOf(tb: CatTable, c: [string, string], i: number): Cell {
  const h = hash(`${tb.name}.${c[0]}.${i}`);
  const [name, type] = c;
  if (isKey(name) && type === "integer") return i + 1;
  if (type === "integer") return h % 90 + 1;
  if (type === "decimal" || type === "float") return isRate(name) ? (h % 1000 / 10).toFixed(1) : (1000 + (h % 900000) + (h % 100) / 100).toFixed(2);
  if (type === "date") return `2026-${String(1 + (h % 11)).padStart(2, "0")}-${String(1 + (h % 28)).padStart(2, "0")}`;
  if (type === "datetime") return `2026-${String(1 + (h % 11)).padStart(2, "0")}-${String(1 + (h % 28)).padStart(2, "0")}T10:15:00`;
  if (type === "boolean") return h % 2 === 0;
  if (/phone|телефон/i.test(name)) return `+7 7${String(h % 100).padStart(2, "0")} ${String(h % 1000).padStart(3, "0")} ${String(h % 100).padStart(2, "0")} ${String((h >> 3) % 100).padStart(2, "0")}`;
  if (/currency|валюта/i.test(name)) return h % 9 === 0 ? "USD" : "KZT";
  if (/status/i.test(name)) return ["done", "new", "cancelled", "paid"][h % 4]!;
  if (/branch|region|филиал|name|city/i.test(name)) return ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау"][h % 6]!;
  return `${name} ${h % 500}`;
}

/** Первые строки таблицы как есть. Скрытые колонки возвращаются помеченными: человеку они видны, модели не уходят. */
export function tableRows(core: FakeCore, ps: PState, p: { source: string; table: string; limit: number }): { columns: ResultColumn[]; rows: Cell[][]; more: boolean } {
  const s = srcFor(core, ps, p.source, p.table);
  if (!s) throw err("not_found", "Источника нет");
  const tb = core.tablesOf(ps, s).find((x) => x.name === p.table);
  if (!tb) throw err("not_found", `Таблицы «${p.table}» нет`);
  if (!tb.access) throw err("no_access", `Нет права читать таблицу «${p.table}»`, { hint: "Нужно право на чтение: «Как получить доступ» подскажет, что попросить." });
  if (p.table.includes("broken")) throw err("pg_timeout", "Сервер не ответил за 10 секунд");
  const total = tb.rows ?? 100;
  const n = Math.min(p.limit, total);
  const columns: ResultColumn[] = tb.cols.map((c) => col(c[0], c[1] as ResultColumn["type"], null, s.hidden.includes(`${tb.name}.${c[0]}`)));
  const rows = Array.from({ length: n }, (_, i) => tb.cols.map((c) => cellOf(tb, c, i)));
  return { columns, rows, more: total > n };
}

export function grantSql(core: FakeCore, ps: PState, p: { source: string; schemas?: string[] }): { sql: string; schemas: string[] } {
  const s = ps.sources.find((x) => x.id === p.source);
  if (!s) throw err("not_found", "Источника нет");
  const closed = [...new Set(core.tablesOf(ps, s).filter((x) => !x.access).map((x) => x.name.split(".")[0]!))];
  const schemas = (p.schemas?.length ? p.schemas : closed).slice(0, 40);
  const role = s.pg?.user ?? "provenum_ro";
  const sql = schemas.map((x) => `GRANT USAGE ON SCHEMA ${x} TO ${role};\nGRANT SELECT ON ALL TABLES IN SCHEMA ${x} TO ${role};`).join("\n");
  return { sql, schemas };
}

/** Предложение сборки по типам колонок и названиям: ключи не суммируются, доли и цены усредняются. */
export function buildOptionsFor(core: FakeCore, ps: PState, s: Source, table: string): BuildOptions {
  const tb = core.tablesOf(ps, s).find((x) => x.name === table);
  if (!tb) throw err("not_found", `Таблицы «${table}» нет`);
  if (!tb.access) throw err("no_access", `Нет права читать таблицу «${table}»`);
  const until = s.dataUntil ?? "2026-11-30";
  const dates = tb.cols.filter((c) => c[1] === "date" || c[1] === "datetime").map((c) => ({ column: c[0], label: labelOf(c[0]), from: "2024-01-01", until }));
  const meas = tb.cols.filter((c) => ["integer", "decimal", "float"].includes(c[1]) && !isKey(c[0]));
  const measures: BuildOptions["measures"] = meas.slice(0, 8).map((c, i) => {
    const rate = isRate(c[0]);
    const aggs: Agg[] = rate ? ["avg", "min", "max"] : ["sum", "avg", "min", "max"];
    return { column: c[0], label: labelOf(c[0]), unit: /amount|сумма|salary|paid/i.test(c[0]) ? "₸" : rate && /pct|доля|share/i.test(c[0]) ? "%" : null, agg: aggs[0]!, aggs, suggested: i < 3, ...(rate ? { note: "Это доля или цена: складывать нельзя, берём среднее." } : {}) };
  });
  const dims: BuildOptions["dims"] = tb.cols.filter((c) => c[1] === "text").map((c) => ({ column: c[0], label: labelOf(c[0]), distinct: /currency/i.test(c[0]) ? 2 : /status/i.test(c[0]) ? 4 : /method/i.test(c[0]) ? 4 : /note|name|full/i.test(c[0]) ? null : /branch|region/i.test(c[0]) ? 6 : 12 }))
    .map((d, i, a) => ({ ...d, suggested: d.distinct != null && d.distinct <= 20 && a.slice(0, i).filter((x) => x.distinct != null && x.distinct <= 20).length < 2 }));
  const warnings: string[] = [];
  if (/payments|orders/.test(table)) warnings.push("Строки повторяются по ключу: сумма может быть завышена. Проверьте плитку перед тем, как опираться на число.");
  if (dates.length === 0) warnings.push("В таблице нет даты: дашборд будет без времени.");
  return { table, source: s.kind === "file" ? "local" : s.id, title: `${tb.comment || table}: главное`, dates, grain: dates.length ? "month" : null, measures, dims, warnings };
}

export function planPeriod(until: string): { start: string; end: string } {
  const [y, m] = until.split("-").map(Number) as [number, number];
  const endY = m === 12 ? y + 1 : y, endM = m === 12 ? 1 : m + 1; // конец не входит: первое число следующего месяца
  return { start: `${endY - 1}-${String(endM).padStart(2, "0")}-01`, end: `${endY}-${String(endM).padStart(2, "0")}-01` };
}

const AGG_SQL: Record<Agg, string> = { sum: "sum", avg: "avg", min: "min", max: "max", count: "count" };

/** Создаёт анализ с шагами и дашборд с плитками, одной отменой. Плитки считает задание. */
export function buildDashboard(core: FakeCore, ps: PState, p: { source: string; table: string; title: string; plan: BuildPlan }): { dashboard: Dashboard; analysis: string; job: string } {
  const s = srcFor(core, ps, p.source, p.table) ?? ((): never => { throw err("not_found", "Источника нет"); })();
  const tb = core.tablesOf(ps, s).find((x) => x.name === p.table);
  if (!tb) throw err("not_found", `Таблицы «${p.table}» нет`);
  if (!tb.access) throw err("no_access", `Нет права читать таблицу «${p.table}»`);
  if (p.plan.measures.length === 0) throw err("bad_request", "Не выбран ни один показатель");
  const id = ++core.seq;
  const aid = `bld${id}`, did = `d${id}`;
  const date = p.plan.date, grain: Grain = p.plan.grain ?? "month";
  const where = date && p.plan.period ? `\nWHERE ${date} >= '${p.plan.period.start}' AND ${date} < '${p.plan.period.end}'` : "";
  const mCol = (m: BuildPlan["measures"][number]) => (m.column ? `${AGG_SQL[m.agg]}(${m.column})` : "count(*)");
  const mLabel = (m: BuildPlan["measures"][number]) => (m.column ? labelOf(m.column) : "Число строк");
  const steps: Step[] = []; const tiles: Tile[] = []; const plans = new Map<string, { kind: "num" | "line" | "bar"; m: BuildPlan["measures"][number]; dim?: string }>();
  let y = 0;
  const add = (kind: "num" | "line" | "bar", m: BuildPlan["measures"][number], dim: string | undefined, chart: Chart, title: string, sql: string, at: Tile["at"]) => {
    const sid = `s${steps.length + 1}`;
    steps.push(mkStep(sid, title, "sql", { sql, source: s.kind === "file" ? "local" : s.id, chart, author: "user", reviewed: true }));
    plans.set(sid, { kind, m, dim });
    tiles.push({ id: `t${tiles.length + 1}`, stepId: sid, analysisId: aid, title, at, params: { period: "period" }, ignores: [], chart, result: null, state: "not_checked", stale: false, preview: [] });
  };
  const ms = p.plan.measures.slice(0, 6);
  ms.forEach((m, i) => add("num", m, undefined, { type: "table", y: [] }, `${mLabel(m)}${m.agg === "avg" ? " (среднее)" : ""}`, `SELECT ${mCol(m)} AS "${mLabel(m)}"\nFROM ${p.table}${where}`, { x: (i % 4) * 3, y: 0, w: 3, h: 2 }));
  y = 2;
  if (date) ms.slice(0, 3).forEach((m, i) => {
    add("line", m, undefined, { type: "line", x: "период", y: [mLabel(m)] }, `${mLabel(m)} по времени`, `SELECT date_trunc('${grain}', ${date}) AS период, ${mCol(m)} AS "${mLabel(m)}"\nFROM ${p.table}${where}\nGROUP BY 1\nORDER BY 1`, { x: (i % 2) * 6, y: y + Math.floor(i / 2) * 3, w: 6, h: 3 });
  });
  y += date ? Math.ceil(Math.min(3, ms.length) / 2) * 3 : 0;
  p.plan.dims.slice(0, 3).forEach((d, i) => {
    const m = ms[0]!;
    add("bar", m, d, { type: "bar", x: labelOf(d), y: [mLabel(m)], limit: 10, other: true }, `${mLabel(m)} по полю «${labelOf(d)}»`, `SELECT ${d} AS "${labelOf(d)}", ${mCol(m)} AS "${mLabel(m)}"\nFROM ${p.table}${where}\nGROUP BY 1\nORDER BY 2 DESC`, { x: (i % 2) * 6, y: y + Math.floor(i / 2) * 3, w: 6, h: 3 });
  });
  const period: { name: string; type: "date_range"; value: { start: string; end: string } }[] = p.plan.period ? [{ name: "period", type: "date_range", value: p.plan.period }] : [];
  const analysis: Analysis = { id: aid, title: p.title, params: period, steps, state: "not_checked", stale: false, conversation: [] };
  const dash: Dashboard = { id: did, title: p.title, params: period, tiles, state: "not_checked", dataUntil: s.dataUntil, refreshedAt: null };
  core.mutate(ps, () => { ps.analyses.push(analysis); ps.dashboards.push(dash); });
  const jobId = core.nextJob(); const job = core.jobs.get(jobId)!;
  void (async () => {
    const warn = /payments|orders/.test(p.table);
    for (let i = 0; i < tiles.length; i++) {
      if (job.cancelled) { core.emit({ type: "job.done", job: jobId, error: err("canceled", "Остановлено") }); return; }
      core.emit({ type: "job.progress", job: jobId, done: i, total: tiles.length, text: tiles[i]!.title });
      await sleep(350);
      const st = steps[i]!, tl = tiles[i]!, pl = plans.get(st.id)!;
      const unit = pl.m.column ? (pl.m.agg === "avg" && /pct|share/i.test(pl.m.column) ? "%" : /amount|сумма/i.test(pl.m.column) ? "₸" : null) : null;
      const val = (k: number) => (unit === "%" ? 20 + (hash(`${st.id}${k}`) % 600) / 10 : pl.m.agg === "avg" || pl.m.agg === "min" || pl.m.agg === "max" ? 50 + (hash(`${st.id}${k}`) % 5000) / 10 : 100000 + (hash(`${st.id}${k}`) % 90000000) / 10).toFixed(1);
      let res;
      if (pl.kind === "num") res = mkRes(ps, st.id, "gen", [col(mLabel(pl.m), "decimal", unit)], [[val(0)]], undefined, undefined, 120);
      else if (pl.kind === "line") {
        const [sy, sm] = (p.plan.period?.start ?? "2025-12-01").split("-").map(Number) as [number, number];
        const rows = Array.from({ length: 12 }, (_, k) => { const mm = sm - 1 + k; return [`${sy + Math.floor(mm / 12)}-${String(mm % 12 + 1).padStart(2, "0")}-01`, val(k)] as Cell[]; });
        res = mkRes(ps, st.id, "gen", [col("период", "date", null, false, { dateStep: grain === "day" ? undefined : grain }), col(mLabel(pl.m), "decimal", unit)], rows, undefined, undefined, 180);
      } else {
        const names = ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау", "Павлодар", "Семей", "Тараз", "Костанай", "Уральск", "Кызылорда"];
        const rows = [...names.map((n, k) => [n, val(k)] as Cell[])].sort((a, b) => Number(b[1]) - Number(a[1])).slice(0, 11);
        rows[10] = ["Остальные", val(99)];
        res = mkRes(ps, st.id, "gen", [col(labelOf(pl.dim!), "text"), col(mLabel(pl.m), "decimal", unit)], rows, undefined, undefined, 220);
      }
      st.result = res.info; st.error = undefined;
      refreshStep(ps, st);
      if (warn && !st.findings.length && i === 0) { st.state = "warning"; st.findings = [{ id: "dup", result: "warning", title: "Строки могут повторяться", message: "Сумма может быть завышена: в таблице повторяются ключи.", fix: "Проверьте ключ таблицы." }]; }
      tl.result = st.result; tl.state = st.state; tl.preview = Array.from({ length: Math.min(res.total, 12) }, (_, k) => res.rowAt(k));
      syncAnalysis(analysis);
      core.emit({ type: "step.changed", project: ps.path, analysis: aid, step: structuredClone(st) });
      core.emit({ type: "dashboard.changed", project: ps.path, dashboard: did });
    }
    dash.refreshedAt = now();
    dash.state = tiles.some((x) => x.state === "warning") ? "warning" : "clean";
    core.emit({ type: "project.changed", project: ps.path });
    core.emit({ type: "dashboard.changed", project: ps.path, dashboard: did });
    core.emit({ type: "job.done", job: jobId });
  })();
  return { dashboard: structuredClone(dash), analysis: aid, job: jobId };
}

/** Проверка выбранных таблиц вопроса: один источник, таблицы есть, право есть. Отказ до обращения к модели. */
export function checkAttach(core: FakeCore, ps: PState, attach: { kind: string; id: string; source?: string }[]): TableRef[] {
  const tabs = attach.filter((a) => a.kind === "table");
  if (tabs.length === 0) return [];
  const sources = new Set(tabs.map((a) => a.source));
  if (sources.size > 1) throw err("bad_request", "Таблицы из разных источников нельзя взять в один вопрос: выберите таблицы из одного источника.");
  const refs: TableRef[] = [];
  for (const a of tabs) {
    const s = srcFor(core, ps, a.source ?? "", a.id);
    const tb = s && core.tablesOf(ps, s).find((x) => x.name === a.id);
    if (!s || !tb) throw err("not_found", `Таблицы «${a.id}» нет`);
    if (!tb.access) throw err("no_access", `Нет права читать таблицу «${a.id}»`, { hint: "Нужно право на чтение." });
    refs.push({ source: s.kind === "file" ? "local" : s.id, name: a.id });
  }
  return refs;
}

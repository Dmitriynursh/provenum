// Состояние проекта в памяти, результаты и паспорта. Поддельное ядро: только для разработки и тестов.
import type {
  Analysis, AnalysisCard, Cell, Chart, Dashboard, Fact, Finding, HumanQuestion, JournalTurn, Passport, Project, ProjectCard,
  ResultColumn, ResultInfo, RpcError, SentItem, Source, State, Step, Turn, ValueRef,
} from "../types";
import { DEMOS, type Demo, catalogOf, diff, fx, pct, sum } from "./data";

export interface Res {
  ref: string; columns: ResultColumn[]; total: number; rowAt: (i: number) => Cell[]; info: ResultInfo; kind: StepKind;
  sortCache: Map<string, Uint32Array | number[]>;
}
export type StepKind = "dim" | "cat" | "debt" | "big" | "gen";

export interface PState {
  path: string; card: ProjectCard; demo: Demo; trusted: boolean; timezone: string;
  dateChoice: 0 | 1 | null; unitAnswered: boolean;
  sources: Source[]; analyses: Analysis[]; dashboards: Dashboard[]; results: Map<string, Res>;
  kinds: Map<string, StepKind>; versions: Map<string, number>;
  facts: Fact[]; questions: HumanQuestion[];
  undo: Snapshot[]; redo: Snapshot[]; journal: JournalTurn[]; sent: Map<string, SentItem[]>;
  failTiles: Set<string>;
  qa?: Record<string, QaRec>; qprev?: Record<string, { label: string; at: string }>; // ответы на вопросы и что отвечали до отмены
}
export interface QaRec { option: string; other?: string; at: string; changed: string[]; affected: number }
interface Snapshot { analyses: Analysis[]; dashboards: Dashboard[]; dateChoice: 0 | 1 | null; sources: Source[] }

/** Число из точного представления в русскую запись для готовых фраз ядра. */
export const rn = (s: string) => s.replace("-", "\u2212").replace(".", ",");
export const now = () => new Date().toISOString();
export const clone = <T,>(x: T): T => structuredClone(x);
export const err = (code: string, message: string, extra: Partial<RpcError> = {}): RpcError => ({ code, message, ...extra });


export function dimSql(d: Demo, which: "a" | "b", dc: 0 | 1): string {
  const q = d.sql;
  const col = d.dateCols[dc]!;
  const w = which === "a" ? [] : [q.one];
  const x = which === "a" ? q.a : q.b;
  const j = which === "a" ? q.ja : q.jb;
  const where = [...w, ...q.w, `${col} >= {{period.start}}`, `${col} <  {{period.end}}`].join("\n  AND ");
  return `SELECT ${x},\n       date_trunc('month', ${col}) AS месяц,\n       ${q.g}\nFROM ${q.f}${j ? "\n" + j : ""}\nWHERE ${where}\nGROUP BY 1, 2`;
}

export function mkRes(ps: PState, stepId: string, kind: StepKind, columns: ResultColumn[], rows: Cell[][] | null, total?: number, rowAt?: (i: number) => Cell[], ms = 300): Res {
  const v = (ps.versions.get(stepId) ?? 0) + 1;
  ps.versions.set(stepId, v);
  const ref = `res:${ps.path}:${stepId}:${v}`;
  const info: ResultInfo = { ref, columns, rows: total ?? rows!.length, truncated: false, executedAt: now(), durationMs: ms };
  const res: Res = { ref, columns, total: total ?? rows!.length, rowAt: rowAt ?? ((i) => rows![i]!), info, kind, sortCache: new Map() };
  ps.results.set(ref, res);
  return res;
}

export const col = (name: string, type: ResultColumn["type"], unit: string | null = null, hidden = false, extra: Partial<ResultColumn> = {}): ResultColumn => ({ name, type, unit, hidden, ...extra });

// --- миллион строк без хранения: значения вычисляются по номеру
const BIG_BRANCH = ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау"];
export const BIG_ROWS = 1_000_000;
function bigRow(i: number): Cell[] {
  const h = (i * 2654435761) >>> 0;
  const amount = 5000 + (h % 4_000_000) + (h % 100) / 100;
  const day = 1 + (h % 30);
  return [i + 1, BIG_BRANCH[h % 6]!, `2026-11-${String(day).padStart(2, "0")}`, amount.toFixed(2), h % 97 === 0 ? "USD" : "KZT", `+7 7${String(h % 100).padStart(2, "0")} ${String(h % 1000).padStart(3, "0")} ${String(i % 100).padStart(2, "0")} ${String(h % 97).padStart(2, "0")}`];
}

/** Подключаемый расчёт шагов (дашборд «Продажи: редактор»). */
export const hooks: { exec?: (ps: PState, step: Step) => Res | null } = {};

export function execStep(ps: PState, step: Step, kindHint?: StepKind): Res | RpcError {
  const hooked = hooks.exec?.(ps, step);
  if (hooked) return hooked;
  const d = ps.demo;
  const sql = step.sql ?? "";
  if (!sql.trim()) return err("empty_sql", "В шаге нет запроса", { hint: "Напишите запрос или удалите шаг." });
  const bad = /ошибк|syntax/i.exec(sql);
  if (bad) return err("bad_sql", `Ошибка в запросе рядом с «${bad[0]}»`, { position: bad.index, hint: "Проверьте слово в этом месте." });
  let depth = 0;
  for (let i = 0; i < sql.length; i++) {
    if (sql[i] === "(") depth++;
    if (sql[i] === ")") depth--;
    if (depth < 0) return err("bad_sql", "Лишняя закрывающая скобка", { position: i });
  }
  if (depth > 0) return err("bad_sql", "Не закрыта скобка", { position: sql.lastIndexOf("(") });
  const kind = kindHint ?? ps.kinds.get(step.id) ?? "gen";
  const dc = ps.dateChoice ?? 0;
  const D = d.D[dc]!;
  const dec = d.dec;
  const pcName = "процент";
  if (kind === "dim") {
    const rows = d.A.map((a, i) => [a, fx(D.o[i]!, dec), fx(D.n[i]!, dec), diff(D.n[i]!, D.o[i]!, dec), pct(D.n[i]!, D.o[i]!)] as Cell[]);
    return mkRes(ps, step.id, kind, [col(d.dim.toLowerCase(), "text"), col("октябрь", "decimal", d.unit), col("ноябрь", "decimal", d.unit), col("изменение", "decimal", d.unit), col(pcName, "decimal", "%")], rows, undefined, undefined, 420);
  }
  if (kind === "cat") {
    const rows = d.B.map((b, i) => [b, fx(D.co[i]!, dec), fx(D.cn[i]!, dec), diff(D.cn[i]!, D.co[i]!, dec), pct(D.cn[i]!, D.co[i]!)] as Cell[]);
    return mkRes(ps, step.id, kind, [col(d.cat.toLowerCase(), "text"), col("октябрь", "decimal", d.unit), col("ноябрь", "decimal", d.unit), col("изменение", "decimal", d.unit), col(pcName, "decimal", "%")], rows, undefined, undefined, 310);
  }
  if (step.id === "heat") {
    const months = ["октябрь", "ноябрь"];
    const rows = d.A.flatMap((a, i) => [[a, months[0]!, fx(D.o[i]!, dec)], [a, months[1]!, fx(D.n[i]!, dec)]] as Cell[][]);
    return mkRes(ps, step.id, "gen", [col(d.dim.toLowerCase(), "text"), col("месяц", "text"), col("значение", "decimal", d.unit)], rows, undefined, undefined, 260);
  }
  if (step.id === "kpi") {
    const o = sum(D.o), n = sum(D.n);
    return mkRes(ps, step.id, "gen", [col(d.metric.toLowerCase(), "decimal", d.unit), col("в октябре", "decimal", d.unit), col("изменение, %", "decimal", "%")], [[fx(n, dec), fx(o, dec), pct(n, o)]], undefined, undefined, 150);
  }
  if (kind === "debt") {
    const rows = d.debt.rows.map(([n, v]) => [n, fx(v, d.debt.dec)] as Cell[]);
    return mkRes(ps, step.id, kind, [col(d.debt.col.toLowerCase(), "text"), col(d.debt.unit.replace(/\s/g, "_"), "decimal", d.debt.unit)], rows, undefined, undefined, 200);
  }
  if (kind === "big") {
    return mkRes(ps, step.id, kind, [col("номер", "integer"), col("филиал", "text"), col("дата", "date"), col("сумма", "decimal", "₸"), col("валюта", "text", null, false, { unitKey: true }), col("телефон", "text", null, true)], null, BIG_ROWS, bigRow, 2100);
  }
  // интервал, неопределённое число и т. п.: служба отдаёт колонку вида other с готовым текстом
  if (/interval|age\(|'NaN'|infinity/i.test(sql)) {
    return mkRes(ps, step.id, "gen", [col("филиал", "text"), col("срок", "other"), col("значение", "decimal", d.unit)], [["Север", "32 дн. 00:00:00", fx(1000, 1)], ["Юг", "не число", fx(1037, 1)], ["Запад", "бесконечность", fx(1074, 1)]] as Cell[][], undefined, undefined, 120);
  }
  // запрос с date_trunc доказывает шаг дат: отдаём настоящие даты и dateStep
  const dt = /date_trunc\(\s*'(year|quarter|month|week)'/i.exec(sql);
  if (dt) {
    const grain = dt[1]!.toLowerCase() as "year" | "quarter" | "month" | "week";
    const dates = grain === "year" ? ["2023-01-01", "2024-01-01", "2025-01-01"] : grain === "quarter" ? ["2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01"] : grain === "week" ? ["2025-01-06", "2025-01-13", "2025-01-20", "2025-01-27"] : ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01", "2025-05-01", "2025-06-01"];
    return mkRes(ps, step.id, "gen", [col("период", /timestamptz|at time zone/i.test(sql) ? "datetime" : "date", null, false, { dateStep: grain }), col("значение", "decimal", d.unit)], dates.map((x, i) => [/timestamptz|at time zone/i.test(sql) ? `${x}T00:00:00+05:00` : x, fx(1000 + i * 37, 1)] as Cell[]), undefined, undefined, 150);
  }
  const rows = ["июн", "июл", "авг", "сен", "окт", "ноя"].map((m, i) => [m, fx(1000 + i * 37 + (i % 2) * 11.5, 1)] as Cell[]);
  return mkRes(ps, step.id, "gen", [col("месяц", "text"), col("значение", "decimal", d.unit)], rows, undefined, undefined, 180);
}

// --- состояние шага
export function findingsFor(ps: PState, step: Step): Finding[] {
  if (step.kind !== "sql" || !step.result) return [];
  if (step.id.startsWith("ed-")) return []; // «Продажи: редактор»: проверок нет, данные собраны для показа вида
  const d = ps.demo;
  const k = ps.kinds.get(step.id);
  const out: Finding[] = [];
  if (k === "dim" || k === "cat") {
    out.push(ps.dateChoice == null
      ? { id: "date", result: "warning", title: "Дата периода", message: `Есть ещё ${d.dateNames[1]}, выбор меняет число. Сейчас месяц определён по ${d.dates[0]}: это предположение.`, fix: `Подтвердите, по какой дате считать месяц.` }
      : { id: "date", result: "clean", title: "Дата периода", message: `Вы подтвердили: по ${d.dates[ps.dateChoice]}`, fix: "" });
    // номер вопроса, из-за которого оговорка
    if (ps.dateChoice == null) out[out.length - 1]!.question = "q-date";
    out.push({ id: "dup", result: "clean", title: "Ничего не посчитано дважды", message: "", fix: "" });
    out.push({ id: "filter", result: "clean", title: d.filt, message: "Отбор виден в запросе", fix: "" });
    out.push({ id: "sum", result: "clean", title: "Части сходятся с итогом", message: "", fix: "" });
  } else if (k === "debt") {
    out.push({ id: "date", result: "clean", title: "Взята одна дата", message: "", fix: "" }, { id: "dup", result: "clean", title: "Ничего не посчитано дважды", message: "", fix: "" }, { id: "sum", result: "clean", title: "Части сходятся с итогом", message: "", fix: "" });
  } else if (k === "big") {
    out.push({ id: "limit", result: "warning", title: "Показана часть строк", message: "Строк больше, чем помещается в отчёт. Итоги по такой таблице считайте запросом, а не по экрану.", fix: "Добавьте группировку или отбор." });
  } else {
    if (/запрет/i.test(step.sql ?? "")) out.push({ id: "Ч-05", result: "blocked", title: "В сумме смешаны валюты", message: "В колонке суммы есть тенге и доллары, складывать их нельзя: итог был бы бессмысленным.", fix: "Добавьте отбор по одной валюте или сгруппируйте по валюте." }, { id: "Ч-09", result: "warning", title: "Нет отбора по периоду", message: "Запрос читает все даты.", fix: "Добавьте период." });
    out.push({ id: "dup", result: "not_checked", title: "Повторы не проверены", message: "Нет ключа, по которому можно проверить повторы.", fix: "Укажите ключ в знаниях." });
  }
  return out;
}

export function stateOf(step: Step): State {
  if (step.error) return "blocked";
  if (step.kind === "text") return step.stale ? "not_checked" : "clean";
  if (!step.result) return "not_checked";
  const open = step.findings.filter((f) => !step.accepted.some((a) => a.check === f.id));
  if (open.some((f) => f.result === "blocked")) return "blocked";
  if (open.some((f) => f.result === "warning")) return "warning";
  if (open.some((f) => f.result === "not_checked")) return "not_checked";
  return step.accepted.length ? "accepted" : "clean";
}

export function refreshStep(ps: PState, step: Step): void {
  step.findings = findingsFor(ps, step);
  step.state = stateOf(step);
}

export function analysisState(a: Analysis): State {
  const order: State[] = ["blocked", "warning", "not_checked", "accepted", "clean"];
  for (const s of order) if (a.steps.some((st) => st.state === s)) return s;
  return "not_checked";
}

const ORDER: State[] = ["blocked", "warning", "not_checked", "accepted", "clean"];
const worst = (list: State[]): State => ORDER.find((x) => list.includes(x)) ?? "clean";

/** Состояние числа и текста не лучше, чем у шага, на который они ссылаются. Один шаг даёт одно состояние везде. */
function syncRefs(a: Analysis, refs: Record<string, ValueRef> | undefined): State[] {
  const out: State[] = [];
  for (const r of Object.values(refs ?? {})) {
    const sid = r.result.split(":").at(-2);
    const st = a.steps.find((x) => x.id === sid);
    if (!st) { out.push(r.state ?? "clean"); continue; }
    if (st.result) r.result = st.result.ref;
    r.state = st.stale && st.state !== "blocked" ? "not_checked" : st.state;
    out.push(r.state);
  }
  return out;
}

export function syncAnalysis(a: Analysis): Analysis {
  for (const t of a.conversation) if (t.answer) syncRefs(a, t.answer.refs);
  for (const s of a.steps) if (s.kind === "text" && s.refs) { const list = syncRefs(a, s.refs); s.state = worst(list.length ? [...list, ...(s.stale ? ["not_checked" as State] : [])] : [s.state]); }
  a.state = analysisState(a);
  a.stale = a.steps.some((s) => s.stale);
  return a;
}

// --- паспорт
function unitText(u: string | null): string {
  return u ? ` ${u}` : "";
}

export function makePassport(ps: PState, ref: string, column: string, keyIn: Record<string, Cell> | undefined, row?: number): Passport | RpcError {
  const res = ps.results.get(ref);
  if (!res) return err("result_gone", "Результат больше не хранится", { hint: "Выполните шаг заново." });
  const d = ps.demo;
  const owner = ps.analyses.flatMap((a) => a.steps.map((s) => ({ a, s }))).find((x) => x.s.result?.ref === ref);
  // ссылка на прежний результат шага: шаг находим по номеру внутри ссылки, он уже устарел
  const stepId = /:([^:]+):\d+$/.exec(ref)?.[1];
  const step = owner?.s ?? (stepId ? ps.analyses.flatMap((a) => a.steps).find((x) => x.id === stepId) ?? null : null);
  const ci = res.columns.findIndex((c) => c.name === column);
  if (ci < 0) return err("bad_request", "Такой колонки нет в результате");
  let key: Record<string, Cell> = keyIn ?? {};
  if (row !== undefined) {
    if (row < 0 || row >= res.total) return err("not_found", "Строки с таким номером нет");
    const r0 = res.rowAt(row);
    key = {};
    res.columns.forEach((c, i) => { if (c.type === "text" && res.kind !== "big" && res.kind !== "gen") key[c.name] = r0[i] ?? null; });
    if (res.kind === "big" || res.kind === "gen") key = { [res.columns[0]!.name]: r0[0] ?? null };
  }
  let value: Cell = null;
  let title = "";
  const keyText = Object.values(key).filter((v) => v != null && v !== "").join(", ");
  if (res.kind === "big" || res.kind === "gen") {
    const first = Object.keys(key)[0];
    for (let i = 0; i < Math.min(res.total, 5000); i++) {
      const r = res.rowAt(i);
      if (!first || String(r[res.columns.findIndex((c) => c.name === first)]) === String(key[first])) { value = r[ci] ?? null; break; }
    }
    title = res.total === 1 ? column : `${column}${keyText ? ", " + keyText : ""}`;
  } else if (key._ === "rest") {
    const D = d.D[ps.dateChoice ?? 0]!;
    const total = sum(D.n) - sum(D.o), a1 = D.n[1]! - D.o[1]!;
    value = (Math.round((total - a1) * 10 ** d.dec) / 10 ** d.dec).toFixed(d.dec);
    title = `${d.dim}: остальные, ноябрь к октябрю`;
  } else if (Object.keys(key).length === 0) {
    const D = d.D[ps.dateChoice ?? 0]!;
    const o = sum(res.kind === "cat" ? D.co : D.o), n = sum(res.kind === "cat" ? D.cn : D.n);
    value = column === "процент" ? pct(n, o) : column === "изменение" ? diff(n, o, d.dec) : column === "октябрь" ? fx(o, d.dec) : fx(n, d.dec);
    title = `${d.metric}, всего`;
  } else {
    const first = Object.keys(key)[0]!;
    const fi = res.columns.findIndex((c) => c.name === first);
    for (let i = 0; i < res.total; i++) {
      const r = res.rowAt(i);
      if (String(r[fi]) === String(key[first])) { value = r[ci] ?? null; break; }
    }
    title = `${keyText}: ${column}${res.kind === "cat" ? `, ${d.A[1]}` : ""}`;
  }
  if (row !== undefined) value = res.rowAt(row)[ci] ?? null;
  const unit = res.columns[ci]!.unit;
  const warn = step ? step.state === "warning" : false;
  const assumed = ps.dateChoice == null && (res.kind === "dim" || res.kind === "cat");
  const findings = step ? step.findings : [];
  const dc = ps.dateChoice ?? 0;
  const dateText = d.dates[dc]!;
  const verdict = res.kind === "big" ? "Число верно для показанных строк. Строк больше, чем в отчёте, итог по ним считайте запросом." : assumed
    ? `Верить с оговоркой: месяц определён по ${dateText}. Это предположение программы, вы его ещё не подтвердили.`
    : step?.state === "not_checked" ? "Не проверено: часть проверок выполнить не удалось, число показано без гарантии."
    : step?.state === "warning" ? "Верить с оговоркой: часть проверок дала замечания."
    : step?.state === "blocked" ? "Верить нельзя: проверки запретили доверять результату."
    : "Можно верить: предположений в расчёте нет, важные проверки пройдены.";
  // знание изменилось, а шаг ещё не пересчитан: вывод «устарело»; запрет остаётся запретом
  const outdated = !!step?.stale && step.state !== "blocked";
  return {
    value, display: value == null ? "" : `${value}${unitText(unit)}`, title,
    staleReason: step?.staleReason,
    state: outdated ? "not_checked" : warn || assumed ? "warning" : step?.state ?? "clean", verdict: outdated ? "Устарело: изменилось знание, пересчитайте." : verdict,
    unit, source: d.src, executedAt: res.info.executedAt, dataUntil: "2026-11-30",
    period: res.kind === "debt" ? null : { column: d.dateCols[dc]!, start: "2026-11-01", end: "2026-12-01" },
    filters: [res.kind === "debt" ? d.debt.filt : d.filt, ...(res.kind === "cat" ? [`только ${d.A[1]}`] : [])],
    tables: (res.kind === "debt" ? d.debt.table : d.tabs[res.kind === "cat" ? 1 : 0]!).split(", ").filter(Boolean),
    assumptions: assumed ? [`Месяц определён по ${d.dates[0]}`] : [],
    knowledge: ps.facts.filter((f) => f.affectsNumbers).slice(0, 3).map((f) => ({ id: f.id, text: f.text, status: f.status })),
    findings, accepted: step?.accepted ?? [], sql: step?.sql ?? "", stepId: step?.id ?? null, stale: step?.stale ?? false, reading: res.kind === "dim" || res.kind === "cat" ? `Разница между ноябрём и октябрём: ${column === "процент" ? "в процентах от октября" : "в единицах показателя"}` : res.kind === "debt" ? "Сумма долга в выбранной группе срока" : res.kind === "big" ? "Значение из одной строки списка" : null, truncated: res.kind === "big",
  };
}

export function refFor(ps: PState, stepId: string, column: string, key: Record<string, Cell>, unit: string | null, display: string, value: string): ValueRef {
  const step = ps.analyses.flatMap((a) => a.steps).find((s) => s.id === stepId);
  return { result: step?.result?.ref ?? "", column, key, value, display, unit, state: step?.state ?? "clean" };
}

// --- ответ-текст анализа
export function answerText(ps: PState): { text: string; refs: Record<string, ValueRef>; head: string } {
  const d = ps.demo, D = d.D[ps.dateChoice ?? 0]!, o = sum(D.o), n = sum(D.n);
  const same = Math.abs((n - o) / o) < 0.005;
  const head = d.heads[same ? 2 : n < o ? 0 : 1];
  const a1 = D.n[1]! - D.o[1]!, t = D.cn[0]! - D.co[0]!, rest = n - o - a1;
  const fixd = (v: number) => (v < 0 ? "\u2212" : "+") + rn(Math.abs(v).toFixed(d.dec));
  const u = d.scale ? ` ${d.scale}` : "";
  const refs: Record<string, ValueRef> = {
    pc: refFor(ps, "a", "процент", {}, "%", `${n < o ? "\u2212" : "+"}${rn(Math.abs((n - o) / o * 100).toFixed(1))} %`, pct(n, o)),
    w: refFor(ps, "a", "ноябрь", {}, d.unit, `${rn(n.toFixed(d.dec))} ${d.unit}`, n.toFixed(d.dec)),
    a1: refFor(ps, "a", "изменение", { [d.dim.toLowerCase()]: d.A[1]! }, d.unit, `${fixd(a1)}${u}`, diff(D.n[1]!, D.o[1]!, d.dec)),
    b0: refFor(ps, "b", "изменение", { [d.cat.toLowerCase()]: d.B[0]! }, d.unit, `${fixd(t)}${u}`, diff(D.cn[0]!, D.co[0]!, d.dec)),
    rest: refFor(ps, "a", "изменение", { _: "rest" }, d.unit, `${rn(rest.toFixed(d.dec))}${u}`, rest.toFixed(d.dec)),
  };
  const text = `${head}: {{pc}} к октябрю, всего {{w}}. Самое большое снижение: ${d.A[1]}, {{a1}}. Внутри больше всего упало «${d.B[0]}»: {{b0}}. ${d.oth} вместе: {{rest}}.`;
  return { text, refs, head };
}

export function mkStep(id: string, title: string, kind: "text" | "sql", extra: Partial<Step> = {}): Step {
  return { id, name: id, title, kind, author: "user", reviewed: true, stale: false, state: "not_checked", findings: [], result: null, accepted: [], ...extra };
}

export function buildProject(demo: Demo, path: string, opts: { name?: string; demo?: boolean } = {}): PState {
  const d = demo;
  const card: ProjectCard = { path, name: opts.name ?? d.name, kind: d.kind === "files" ? "files" : "database", openedAt: now(), missing: false, demo: !!opts.demo };
  const ps: PState = {
    path, card, demo: d, trusted: true, timezone: "Asia/Almaty", dateChoice: null, unitAnswered: false,
    sources: [], analyses: [], dashboards: [], results: new Map(), kinds: new Map(), versions: new Map(),
    facts: [], questions: [], undo: [], redo: [], journal: [], sent: new Map(), failTiles: new Set(),
  };
  const mainSrc: Source = {
    id: "s1", name: d.src, kind: d.kind === "files" ? "file" : "postgres", status: "ready", statusText: d.kind === "files" ? "Файл на этом компьютере" : "Только чтение",
    level: 2, tables: d.kind === "files" ? d.tables.length : catalogOf(d).length, hidden: d.hidden, dataUntil: "2026-11-30", limits: { seconds: 60, rows: 1_000_000 }, readOnly: "yes", warnings: [], favorites: [],
    ...(d.kind === "files" ? {} : { access: { readable: catalogOf(d).filter((x) => x.access).length, total: catalogOf(d).length } }),
    ...(d.kind === "files" ? { file: { path: `C:\\Data\\${d.src}`, sheet: "Лист1", rows: d.tables[0]!.rows } } : { pg: { host: "db.local", port: 5432, database: d.id, user: "analyst_ro", ssl: "prefer" as const } }),
  };
  ps.sources.push(mainSrc);
  d.files.filter((f) => f.name !== d.src).forEach((f, i) => ps.sources.push({
    id: `s${i + 2}`, name: f.name, kind: "file", status: "ready", statusText: "Файл на этом компьютере", level: 2, tables: 1, hidden: [], dataUntil: null,
    limits: { seconds: 60, rows: 1_000_000 }, readOnly: "yes", warnings: [], favorites: [], file: { path: `C:\\Data\\${f.name}`, sheet: f.sheet, rows: f.rows },
  }));
  // знания
  ps.facts = [
    { id: "f-date", source: "s1", table: d.tables[0]!.name, kind: "date", text: `${d.dateNames[0]![0]!.toUpperCase()}${d.dateNames[0]!.slice(1)} определяет месяц`, status: "assumed", basis: `Заполнена у 100 % ${d.own}; есть ещё ${d.dateNames[1]}, заполненная у 97 %`, affectsNumbers: true },
    ...d.know.map(([text, basis], i): Fact => ({ id: `f${i}`, source: "s1", table: d.tables[0]!.name, kind: i === 0 ? "relation" : "rule", text, status: /подтвердили|закрыли/.test(basis) ? "confirmed" : "verified", basis, affectsNumbers: i > 1 })),
    { id: "f-unit", source: "s1", table: d.tables[0]!.name, kind: "unit", text: d.uq[4], status: "assumed", basis: d.uq[5], affectsNumbers: false },
  ];
  ps.facts.forEach((f, i) => { f.uses = [2, 4, 3, 1, 3, 0][i % 6]; });
  ps.questions = [
    { id: "q-date", text: d.ask, basis: "Выбор меняет числа. Ответ запомню для всего проекта.", affects: "Влияет на анализ и дашборд", options: [
      { id: "0", label: `По ${d.dates[0]}`, note: `Так посчитано сейчас: ноябрь ${rn(pct(sum(d.D[0]!.n), sum(d.D[0]!.o)))} %` },
      { id: "1", label: `По ${d.dates[1]}`, note: `Тогда будет: ноябрь ${rn(pct(sum(d.D[1]!.n), sum(d.D[1]!.o)))} %` }] },
    { id: "q-unit", text: d.uq[0], basis: d.uq[1], affects: "Не влияет на числа сейчас", options: [{ id: "yes", label: d.uq[2] }, { id: "no", label: d.uq[3] }] },
  ];
  // анализы
  const sqlA = dimSql(d, "a", 0), sqlB = dimSql(d, "b", 0);
  const stepA = mkStep("a", `${d.metric} ${d.by}`, "sql", { sql: sqlA, source: "s1", chart: { type: "bar", x: d.dim.toLowerCase(), y: ["изменение"] }, author: "agent", reviewed: true });
  const stepB = mkStep("b", `${d.A[1]}: ${d.catBy}`, "sql", { sql: sqlB, source: "s1", chart: { type: "bar", x: d.cat.toLowerCase(), y: ["изменение"] }, author: "agent" });
  const stepT = mkStep("t", "Вывод", "text", { author: "agent" });
  const docA: Analysis = { id: "doc", title: d.doc, params: [
    { name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } },
    { name: "dim", label: d.dim, type: "list", value: [d.A[1]!], options: d.A },
  ], steps: [stepT, stepA, stepB], state: "not_checked", stale: false, conversation: [] };
  ps.kinds.set("a", "dim"); ps.kinds.set("b", "cat");
  for (const s of [stepA, stepB]) { const r = execStep(ps, s); if (!("code" in r)) { s.result = r.info; refreshStep(ps, s); } }
  const stepC = mkStep("c", d.debt.title, "sql", { sql: d.debt.sql, source: "s1", chart: { type: "bar", x: d.debt.col.toLowerCase(), y: [d.debt.unit.replace(/\s/g, "_")] }, author: "user" });
  ps.kinds.set("c", "debt");
  { const r = execStep(ps, stepC); if (!("code" in r)) { stepC.result = r.info; refreshStep(ps, stepC); } }
  const debtA: Analysis = { id: "debt", title: d.debt.title, params: [{ name: "on_date", type: "text", value: "2026-11-30" }], steps: [stepC], state: "clean", stale: false, conversation: [] };
  const stock: Analysis = { id: "stock", title: d.no.title, params: [], steps: [mkStep("st", d.no.title, "sql", { sql: "SELECT * FROM stock.balance_history WHERE day = '2026-11-01'", source: "s1", error: err("no_history", "В таблице остатков нет истории по дням", { hint: "Есть только сегодняшнее значение." }), state: "blocked" })], state: "blocked", stale: false, conversation: [] };
  const stepH = mkStep("heat", `${d.metric} ${d.by} по месяцам`, "sql", { sql: `SELECT ${d.sql.a},\n       date_trunc('month', ${d.dateCols[0]}) AS месяц,\n       ${d.sql.g}\nFROM ${d.sql.f}${d.sql.ja ? "\n" + d.sql.ja : ""}\nGROUP BY 1, 2`, source: "s1", chart: { type: "heat", x: "месяц", series: d.dim.toLowerCase(), y: ["значение"] }, author: "agent" });
  const stepK = mkStep("kpi", `${d.metric}: главное`, "sql", { sql: `SELECT ${d.sql.g}\nFROM ${d.sql.f}`, source: "s1", chart: { type: "table", y: [] }, author: "agent" });
  for (const s0 of [stepH, stepK]) { const r = execStep(ps, s0); if (!("code" in r)) { s0.result = r.info; refreshStep(ps, s0); } }
  const heatA: Analysis = { id: "heat", title: `${d.metric}: сравнение месяцев`, params: [], steps: [stepK, stepH], state: "clean", stale: false, conversation: [] };
  ps.analyses = [docA, heatA, stock, debtA];
  rewriteAnswer(ps, docA);
  if (d.id === "sales") {
    const big = mkStep("big", "Все заказы за ноябрь", "sql", { sql: "SELECT order_id AS номер, b.name AS филиал, ordered_at AS дата, amount AS сумма, currency AS валюта\nFROM sales.orders o JOIN ref.branches b USING (branch_id)\nWHERE ordered_at >= '2026-11-01'", source: "s1", chart: { type: "table", y: [] } });
    ps.kinds.set("big", "big");
    const r = execStep(ps, big); if (!("code" in r)) { big.result = r.info; refreshStep(ps, big); }
    ps.analyses.push({ id: "orders", title: "Заказы построчно", params: [], steps: [big], state: "warning", stale: false, conversation: [] });
  }
  ps.analyses.forEach(syncAnalysis);
  // история разговора для первого анализа
  docA.conversation = [seedTurn(ps)];
  // дашборд
  ps.dashboards = [seedDashboard(ps)];
  ps.journal = [
    { id: "j1", analysisId: "doc", text: d.question, status: "answered", startedAt: "2026-12-26T09:20:00Z", usage: { steps: 7, inputTokens: 18420, cachedTokens: 12800, outputTokens: 1210, money: "0.06", currency: "USD", seconds: 8 }, queries: 2, sentSummary: `Схема данных и ${(d.A.length + d.B.length) * 2} строк итогов: ${d.by} и ${d.catBy}.` },
    { id: "j2", analysisId: "stock", text: d.no.title, status: "declined", startedAt: "2026-12-25T15:02:00Z", usage: { steps: 2, inputTokens: 3100, cachedTokens: 0, outputTokens: 180, money: "0.02", currency: "USD", seconds: 4 }, queries: 1, sentSummary: "Только схема. Чисел не отправлено." },
    { id: "j3", analysisId: "debt", text: d.debt.title, status: "answered", startedAt: "2026-12-25T11:40:00Z", usage: { steps: 3, inputTokens: 5200, cachedTokens: 2000, outputTokens: 400, money: "0.02", currency: "USD", seconds: 3 }, queries: 1, sentSummary: `Схема и ${d.debt.rows.length} строки итогов.` },
  ];
  ps.journal.forEach((j) => ps.sent.set(j.id, [
    { at: j.startedAt, model: "model-x", level: 2, tokens: j.usage.inputTokens, content: `таблица  ${d.tables[0]!.name}\nколонки  ${d.tables[0]!.cols.map((c) => c[0]).slice(0, 4).join(", ")}\n${j.sentSummary}` },
  ]));
  return ps;
}

export function rewriteAnswer(ps: PState, a: Analysis): void {
  const t = a.steps.find((s) => s.id === "t");
  if (!t) return;
  const ans = answerText(ps);
  t.text = ans.text; t.refs = ans.refs; t.title = ans.head; t.stale = false; refreshStep(ps, t);
}

function seedTurn(ps: PState): Turn {
  const d = ps.demo;
  const ans = answerText(ps);
  return {
    id: "turn-0", text: d.question, mode: "work", startedAt: "2026-12-26T09:20:00Z", status: "answered",
    plan: ["Найти нужные данные и дату", `Посчитать ${d.by}`, "Разложить самое большое изменение", "Проверить, что части сходятся"].map((text, i) => ({ id: `p${i}`, text, status: "done" as const })),
    activity: [
      { id: "ac1", kind: "read", title: `Прочитал описание ${d.tables.length} таблиц`, detail: `${d.tables.map((t) => t.name).slice(0, 3).join(", ")}. Строки таблиц модели не отправлялись.`, status: "done", seconds: 0.2 },
      { id: "ac2", kind: "think", title: `Есть две даты, взял: ${d.dateNames[0]}`, detail: `Есть ещё ${d.dateNames[1]}. Выбранная заполнена у всех ${d.own}, вторая у 97 %. Это предположение, спрошу вас в конце.`, status: "done", seconds: null },
      { id: "ac3", kind: "query", title: `Запрос: ${d.metric.toLowerCase()} ${d.by}`, detail: `Вернулось ${d.A.length} строк. В каждой группе не меньше 5 ${d.own}, поэтому итоги можно показать модели.`, status: "done", seconds: 0.4, stepId: "a" },
      { id: "ac4", kind: "fix", title: "Исправил: в данных нашлось лишнее", detail: "Проверка нашла строки, которые не должны входить в расчёт. Добавил отбор и выполнил запрос заново.", status: "done", seconds: null, stepId: "a" },
      { id: "ac5", kind: "query", title: `Запрос: ${d.A[1]} ${d.catBy}`, detail: `Вернулось ${d.B.length} строк. Выбрано самое большое снижение.`, status: "done", seconds: 0.3, stepId: "b" },
      { id: "ac6", kind: "check", title: "Проверил: ничего не посчитано дважды", detail: `Части сходятся с общим итогом по строке «${d.A[1]}».`, status: "done", seconds: 0.6 },
      { id: "ac7", kind: "write", title: "Собрал ответ со ссылками на результаты", detail: "Все числа в тексте подставлены программой из результатов запросов.", status: "done", seconds: 0.1, stepId: "t" },
    ],
    question: null, edits: [], answer: { text: ans.text, refs: ans.refs, assumptions: ps.dateChoice == null ? [`Месяц определён по ${d.dates[0]}`] : [], notDone: [d.unknown] },
    reason: "", usage: { steps: 7, inputTokens: 18420, cachedTokens: 12800, outputTokens: 1210, money: "0.06", currency: "USD", seconds: 8 },
  };
}

function seedDashboard(ps: PState): Dashboard {
  const d = ps.demo;
  const mk = (id: string, stepId: string, analysisId: string, title: string, at: { x: number; y: number; w: number; h: number }, chart: Chart, ignores: string[] = []) => {
    const step = ps.analyses.find((a) => a.id === analysisId)!.steps.find((s) => s.id === stepId)!;
    const res = step.result ? ps.results.get(step.result.ref) : null;
    const preview: Cell[][] = res ? Array.from({ length: Math.min(res.total, 12) }, (_, i) => res.rowAt(i)) : [];
    return { id, stepId, analysisId, title, at, params: { period: "period" }, ignores, chart, result: step.result, state: step.state, stale: step.stale, preview };
  };
  return {
    id: "dash", title: `${d.name}: за месяц`, state: "warning", dataUntil: "2026-11-30", refreshedAt: now(),
    params: [{ name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } }],
    tiles: [
      mk("t0", "kpi", "heat", `${d.metric}: главное`, { x: 0, y: 0, w: 12, h: 2 }, { type: "table", y: [] }),
      mk("t5", "heat", "heat", `${d.metric} ${d.by} по месяцам`, { x: 0, y: 5, w: 6, h: 3 }, { type: "heat", x: "месяц", series: d.dim.toLowerCase(), y: ["значение"] }),
      mk("t1", "a", "doc", `${d.metric} ${d.by}`, { x: 0, y: 2, w: 6, h: 3 }, { type: "bar", x: d.dim.toLowerCase(), y: ["изменение"] }),
      mk("t2", "b", "doc", `${d.A[1]}: ${d.catBy}`, { x: 6, y: 2, w: 6, h: 3 }, { type: "bar", x: d.cat.toLowerCase(), y: ["изменение"] }),
      mk("t3", "c", "debt", d.debt.title, { x: 6, y: 5, w: 6, h: 3 }, { type: "pie", x: d.debt.col.toLowerCase(), y: [d.debt.unit.replace(/\s/g, "_")] }, ["period"]),
      mk("t4", "a", "doc", `${d.metric}: октябрь и ноябрь`, { x: 0, y: 8, w: 12, h: 3 }, { type: "bar", x: d.dim.toLowerCase(), y: ["октябрь", "ноябрь"] }),
    ],
  };
}

/** Вопрос ждёт ответа: нет ни записи ответа, ни прежнего выбора. */
export function questionOpen(ps: PState, id: string): boolean {
  if (ps.qa?.[id]) return false;
  return id === "q-date" ? ps.dateChoice == null : !ps.unitAnswered;
}

export function project(ps: PState): Project {
  ps.analyses.forEach(syncAnalysis);
  const D = ps.demo.D[ps.dateChoice ?? 0]!, o = sum(D.o), n = sum(D.n), d0 = ps.demo;
  const series = [o * 0.97, o, o * 1.02, n * 0.99, n * 1.01, n].map((v) => Math.round(v * 10) / 10);
  const headlineOf = (id: string): AnalysisCard["headline"] => id === "doc" ? { display: `${Number(pct(n, o)) > 0 ? "+" : ""}${rn(pct(n, o))} %`, label: "Изменение за месяц", state: "warning", spark: series }
    : id === "debt" ? { display: `${rn(fx(d0.debt.rows.reduce((a, r) => a + r[1], 0), d0.debt.dec))} ${d0.debt.unit}`, label: "Всего долгов", state: "clean" } : null;
  return {
    path: ps.path, name: ps.card.name, timezone: ps.timezone, trusted: ps.trusted, demo: ps.card.demo,
    sources: ps.sources, analyses: ps.analyses.map((a) => ({ id: a.id, title: a.title, state: a.state, stale: a.stale, updatedAt: now(), headline: headlineOf(a.id), ...((a as { forDashboard?: string }).forDashboard ? { forDashboard: (a as { forDashboard?: string }).forDashboard } : {}) })),
    dashboards: ps.dashboards.map((x) => ({ id: x.id, title: x.title, state: x.state, stale: x.tiles.some((tl) => tl.stale), refreshedAt: x.refreshedAt, headline: { display: `${rn(fx(n, d0.dec))} ${d0.scale || d0.unit}`.trim(), label: `${d0.metric} за ноябрь`, state: x.state, spark: series } })),
    questions: ps.questions.filter((q) => questionOpen(ps, q.id)).length, canUndo: ps.undo.length > 0, canRedo: ps.redo.length > 0,
    notice: (ps as PState & { notice?: string | null }).notice ?? null,
  };
}

export function snapshot(ps: PState): void {
  ps.undo.push({ analyses: clone(ps.analyses), dashboards: clone(ps.dashboards), dateChoice: ps.dateChoice, sources: clone(ps.sources) });
  if (ps.undo.length > 50) ps.undo.shift();
  ps.redo = [];
}
export function restore(ps: PState, from: "undo" | "redo"): void {
  const src = from === "undo" ? ps.undo : ps.redo, dst = from === "undo" ? ps.redo : ps.undo;
  const s = src.pop();
  if (!s) return;
  dst.push({ analyses: clone(ps.analyses), dashboards: clone(ps.dashboards), dateChoice: ps.dateChoice, sources: clone(ps.sources) });
  ps.analyses = s.analyses; ps.dashboards = s.dashboards; ps.dateChoice = s.dateChoice; ps.sources = s.sources;
}

export function demoById(id: string): Demo { return DEMOS.find((x) => x.id === id) ?? DEMOS[0]!; }

/** Применить выбор даты: пересчитать оба шага и текст, поменять запросы. */
export function applyDate(ps: PState, choice: 0 | 1): void {
  ps.dateChoice = choice;
  const doc = ps.analyses.find((a) => a.id === "doc");
  if (!doc) return;
  for (const s of doc.steps) {
    if (s.id === "a" || s.id === "b") {
      if (s.author !== "agent_edited_by_user") s.sql = dimSql(ps.demo, s.id as "a" | "b", choice);
      const r = execStep(ps, s);
      if (!("code" in r)) { s.result = r.info; s.stale = false; s.error = undefined; }
      refreshStep(ps, s);
    }
  }
  rewriteAnswer(ps, doc);
  const seed = doc.conversation[0];
  if (seed?.answer) { const ans = answerText(ps); seed.answer = { ...seed.answer, text: ans.text, refs: ans.refs, assumptions: [] }; }
  syncAnalysis(doc);
  for (const dsh of ps.dashboards) for (const t of dsh.tiles) {
    const st = ps.analyses.find((a) => a.id === t.analysisId)?.steps.find((s) => s.id === t.stepId);
    if (st) { t.result = st.result; t.state = st.state; t.stale = st.stale; const res = st.result ? ps.results.get(st.result.ref) : null; if (res) t.preview = Array.from({ length: Math.min(res.total, 12) }, (_, i) => res.rowAt(i)); }
    dsh.state = dsh.tiles.some((x) => x.state === "warning") ? "warning" : "clean";
  }
}

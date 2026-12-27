// Поддельная служба для договора 0.4.0: одна таблица продаж в памяти, плитки дашборда считаются из неё.
// Фильтр, отбор щелчком и провал по датам действительно меняют числа; «Показать строки» сверяет сумму с числом.
// Только для разработки и тестов. Включается: ?editor в адресе или seedEditor(core, ps) в тесте.
import type {
  Analysis, Bins, Waterfall, Cell, Chart, Comparison, DashFilter, Dashboard, DrillRef, FilterColumn, FilterTarget, FilterValues, Live, Param, Pivot, Preset, ResultColumn, ResultInfo, RowsBehind, Step, Tile, TileFilter,
} from "../types";
import { formatDecimalString } from "../../lib/format";
import { type PState, type Res, err, mkRes, mkStep, now, refreshStep, syncAnalysis } from "./engine";

// --- даты ------------------------------------------------------------------------
const DAY = 86_400_000;
const ms = (s: string) => { const [y, m, d] = s.slice(0, 10).split("-").map(Number); return Date.UTC(y!, m! - 1, d!); };
const iso = (v: number) => new Date(v).toISOString().slice(0, 10);
export const addDays = (s: string, n: number) => iso(ms(s) + n * DAY);
export const addMonths = (s: string, n: number) => { const d = new Date(ms(s)); return iso(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, d.getUTCDate())); };
const monthStart = (s: string) => s.slice(0, 8) + "01";
const daysBetween = (a: string, b: string) => Math.round((ms(b) - ms(a)) / DAY);
export const TODAY = "2026-12-27";
export const DATA_FROM = "2025-01-01";
export const DATA_UNTIL = "2026-11-30";
const lang = (_ps: PState): "ru" | "en" => (globalThis as { __fakeCore?: { settings: { language: "ru" | "en" } } }).__fakeCore?.settings.language ?? "ru";
const tr = (ps: PState, ru: string, en: string) => (lang(ps) === "en" ? en : ru);

// --- таблица продаж ---------------------------------------------------------------------
export const BRANCHES = ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау"];
export const PRODUCTS = ["Молоко", "Сыр", "Масло", "Йогурт", "Кефир"];
const COUNTRIES = ["Казахстан", "Казахстан", "Казахстан", "Казахстан", "KZ", "Kazakhstan", "Узбекистан", "Кыргызстан", "Россия", "Germany", "Turkey", "Китай", "Атлантида", null];
export const SOURCE = "s1";
export const TABLE = "sales";

/** Строка продажи; деньги целыми тиынами, чтобы суммы были точными. */
export interface Sale { date: string; branch: string; product: string; country: string | null; gross: number; discount: number; refund: number; amount: number; qty: number }
function rng(seed: number) { return () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
let SALES: Sale[] | null = null;
export function sales(): Sale[] {
  if (SALES) return SALES;
  const r = rng(40), out: Sale[] = [];
  const bf = [1.6, 1.3, 1.0, 0.8, 0.7, 0.55], pf = [1.0, 2.2, 1.7, 1.2, 0.8];
  for (let day = ms(DATA_FROM); day <= ms(DATA_UNTIL); day += DAY) {
    const dt = new Date(day), mo = dt.getUTCMonth(), seas = 1 + 0.18 * Math.sin(((mo - 2) / 12) * Math.PI * 2) + (dt.getUTCFullYear() - 2025) * 0.14;
    BRANCHES.forEach((b, bi) => PRODUCTS.forEach((p, pi) => {
      if (r() > 0.46) return;
      const gross = Math.round((30_000 + r() * 90_000) * bf[bi]! * pf[pi]! * seas * 100);
      const discount = Math.round(gross * (0.02 + r() * 0.05)), refund = r() < 0.08 ? Math.round(gross * 0.06) : 0;
      out.push({ date: iso(day), branch: b, product: p, country: COUNTRIES[Math.floor(r() * (bi === 0 ? COUNTRIES.length : 6))] ?? null, gross, discount, refund, amount: gross - discount - refund, qty: 1 + Math.floor(r() * 9) });
    }));
  }
  return (SALES = out);
}
const cents = (c: number): string => { const neg = c < 0, a = Math.abs(c); return `${neg ? "-" : ""}${Math.floor(a / 100)}.${String(a % 100).padStart(2, "0")}`; };
const COL = (v: Sale, c: string): Cell => (v as unknown as Record<string, Cell>)[c] ?? null;

// --- описание шагов ------------------------------------------------------------------------
const rc = (name: string, type: ResultColumn["type"], unit: string | null = null, extra: Partial<ResultColumn> = {}): ResultColumn => ({ name, type, unit, hidden: false, ...extra });
interface Ctx { start: string; end: string; grain: "year" | "quarter" | "month" | "week" | "day"; }
interface Out { rows: Cell[][]; keys: Record<string, Cell>[] }
interface Spec {
  id: string; title: string; sql: string; columns: (g: Ctx["grain"]) => ResultColumn[]; reads: boolean; chart: Chart;
  pick?: Record<string, string>; // колонка графика → колонка таблицы; даты: "date"
  compute: (rows: Sale[], c: Ctx) => Out;
  /** сводка для сравнения и паспорта: сумма (деньги), число строк, нет */
  agg?: "sum" | "count" | "avg" | "none"; base?: (rows: Sale[]) => Cell;
}
const trunc = (d: string, g: Ctx["grain"]): string => g === "year" ? d.slice(0, 4) + "-01-01" : g === "quarter" ? `${d.slice(0, 4)}-${String(Math.floor((Number(d.slice(5, 7)) - 1) / 3) * 3 + 1).padStart(2, "0")}-01` : g === "month" ? monthStart(d) : g === "week" ? addDays(d, -((new Date(ms(d)).getUTCDay() + 6) % 7)) : d;
const next = (d: string, g: Ctx["grain"]): string => g === "year" ? addMonths(d, 12) : g === "quarter" ? addMonths(d, 3) : g === "month" ? addMonths(d, 1) : g === "week" ? addDays(d, 7) : addDays(d, 1);
const group = <K extends string>(rows: Sale[], key: (s: Sale) => K): Map<K, Sale[]> => { const m = new Map<K, Sale[]>(); for (const s of rows) { const k = key(s); (m.get(k) ?? m.set(k, []).get(k)!).push(s); } return m; };
const sumBy = (rows: Sale[], f: (s: Sale) => number) => rows.reduce((a, s) => a + f(s), 0);

const timeRows = (rows: Sale[], c: Ctx): Out => {
  const m = group(rows, (s) => trunc(s.date, c.grain));
  const keys = [...m.keys()].sort();
  return { rows: keys.map((k) => { const g = m.get(k)!; return [k, cents(sumBy(g, (s) => s.amount)), cents(sumBy(g, (s) => s.discount)), g.length] as Cell[]; }), keys: keys.map((k) => ({ date: `${k}|${next(k, c.grain)}` })) };
};

export const SPECS: Record<string, Spec> = {
  "ed-total": { id: "ed-total", title: "Выручка", sql: "SELECT sum(amount) AS выручка\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}", reads: true, agg: "sum",
    columns: () => [rc("выручка", "decimal", "₸", { additive: true })], chart: { type: "number", y: ["выручка"] },
    compute: (rows) => ({ rows: [[cents(sumBy(rows, (s) => s.amount))]], keys: [{}] }), base: (rows) => cents(sumBy(rows, (s) => s.amount)) },
  "ed-orders": { id: "ed-orders", title: "Продаж", sql: "SELECT count(*) AS продаж\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}", reads: true, agg: "count",
    columns: () => [rc("продаж", "integer", "шт", { additive: true })], chart: { type: "number", y: ["продаж"] },
    compute: (rows) => ({ rows: [[rows.length]], keys: [{}] }), base: (rows) => rows.length },
  "ed-check": { id: "ed-check", title: "Средний чек", sql: "SELECT avg(amount) AS чек\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}", reads: true, agg: "avg",
    columns: () => [rc("чек", "decimal", "₸")], chart: { type: "number", y: ["чек"] },
    compute: (rows) => ({ rows: [[rows.length ? cents(Math.round(sumBy(rows, (s) => s.amount) / rows.length)) : null]], keys: [{}] }), base: (rows) => (rows.length ? cents(Math.round(sumBy(rows, (s) => s.amount) / rows.length)) : null) },
  "ed-month": { id: "ed-month", title: "Выручка по месяцам", sql: "SELECT date_trunc('month', date) AS месяц,\n       sum(amount) AS выручка, sum(discount) AS скидки, count(*) AS продаж\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}\nGROUP BY 1 ORDER BY 1", reads: true, agg: "none",
    columns: (g) => [rc("месяц", "date", null, { dateStep: g }), rc("выручка", "decimal", "₸", { additive: true }), rc("скидки", "decimal", "₸", { additive: true }), rc("продаж", "integer", "шт", { additive: true })],
    chart: { type: "line", x: "месяц", y: ["выручка"] }, pick: { месяц: "date" }, compute: timeRows },
  "ed-branch": { id: "ed-branch", title: "Выручка по филиалам", sql: "SELECT branch AS филиал, sum(amount) AS выручка, count(*) AS продаж\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}\nGROUP BY 1", reads: true, agg: "none",
    columns: () => [rc("филиал", "text"), rc("выручка", "decimal", "₸", { additive: true }), rc("продаж", "integer", "шт", { additive: true })], chart: { type: "bar", x: "филиал", y: ["выручка"] }, pick: { филиал: "branch" },
    compute: (rows) => { const m = group(rows, (s) => s.branch); const ks = BRANCHES.filter((b) => m.has(b)); return { rows: ks.map((k) => [k, cents(sumBy(m.get(k)!, (s) => s.amount)), m.get(k)!.length] as Cell[]), keys: ks.map((k) => ({ branch: k })) }; } },
  "ed-product": { id: "ed-product", title: "Выручка и средний чек по товарам", sql: "SELECT product AS товар, sum(amount) AS выручка, avg(amount) AS чек\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}\nGROUP BY 1", reads: true, agg: "none",
    columns: () => [rc("товар", "text"), rc("выручка", "decimal", "₸", { additive: true }), rc("чек", "decimal", "₸")], chart: { type: "bar", x: "товар", y: ["выручка"] }, pick: { товар: "product" },
    compute: (rows) => { const m = group(rows, (s) => s.product); const ks = PRODUCTS.filter((b) => m.has(b)); return { rows: ks.map((k) => { const g = m.get(k)!; return [k, cents(sumBy(g, (s) => s.amount)), cents(Math.round(sumBy(g, (s) => s.amount) / g.length))] as Cell[]; }), keys: ks.map((k) => ({ product: k })) }; } },
  "ed-matrix": { id: "ed-matrix", title: "Товар и филиал", sql: "SELECT product AS товар, branch AS филиал, sum(amount) AS выручка\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}\nGROUP BY 1, 2", reads: true, agg: "none",
    columns: () => [rc("товар", "text"), rc("филиал", "text"), rc("выручка", "decimal", "₸", { additive: true })], chart: { type: "pivot", rows: ["товар"], cols: ["филиал"], y: ["выручка"] }, pick: { товар: "product", филиал: "branch" },
    compute: (rows) => { const m = group(rows, (s) => `${s.product}\u0001${s.branch}`); const out: Cell[][] = [], keys: Record<string, Cell>[] = []; for (const p of PRODUCTS) for (const b of BRANCHES) { const g = m.get(`${p}\u0001${b}`); if (g) { out.push([p, b, cents(sumBy(g, (s) => s.amount))]); keys.push({ product: p, branch: b }); } } return { rows: out, keys }; } },
  "ed-country": { id: "ed-country", title: "Выручка по странам", sql: "SELECT country AS страна, sum(amount) AS выручка\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}\nGROUP BY 1", reads: true, agg: "none",
    columns: () => [rc("страна", "text"), rc("выручка", "decimal", "₸", { additive: true })], chart: { type: "map", place: "страна", y: ["выручка"] }, pick: { страна: "country" },
    compute: (rows) => { const m = group(rows, (s) => s.country ?? "\u0000"); const ks = [...m.keys()].sort(); return { rows: ks.map((k) => [k === "\u0000" ? null : k, cents(sumBy(m.get(k)!, (s) => s.amount))] as Cell[]), keys: ks.map((k) => ({ country: k === "\u0000" ? null : k })) }; } },
  "ed-wf": { id: "ed-wf", title: "От валовой выручки к чистой", sql: "SELECT 'Валовая' AS статья, sum(gross) FROM sales WHERE …\nUNION ALL SELECT 'Скидки', -sum(discount) …\nUNION ALL SELECT 'Возвраты', -sum(refund) …\nUNION ALL SELECT 'Чистая', sum(amount) …", reads: true, agg: "none",
    columns: () => [rc("статья", "text"), rc("сумма", "decimal", "₸", { additive: true })], chart: { type: "waterfall", x: "статья", y: ["сумма"], total: "Чистая" },
    compute: (rows) => ({ rows: [["Валовая", cents(sumBy(rows, (s) => s.gross))], ["Скидки", cents(-sumBy(rows, (s) => s.discount))], ["Возвраты", cents(-sumBy(rows, (s) => s.refund))], ["Чистая", cents(sumBy(rows, (s) => s.amount))]], keys: [{}, {}, {}, {}] }) },
  "ed-hist": { id: "ed-hist", title: "Размер продажи", sql: "SELECT amount AS сумма\nFROM sales\nWHERE date >= {{period.start}} AND date < {{period.end}}", reads: true, agg: "none",
    columns: () => [rc("сумма", "decimal", "₸")], chart: { type: "histogram", y: ["сумма"] },
    compute: (rows) => ({ rows: rows.map((s) => [cents(s.amount)]), keys: rows.map((s) => ({ date: `${s.date}|${addDays(s.date, 1)}`, branch: s.branch, product: s.product })) }) },
  "ed-funnel": { id: "ed-funnel", title: "Воронка заявок", sql: "SELECT этап, count(*) AS людей\nFROM crm.leads\nWHERE created >= {{period.start}} AND created < {{period.end}}\nGROUP BY 1", reads: false, agg: "none",
    columns: () => [rc("этап", "text"), rc("людей", "integer", null, { additive: true })], chart: { type: "funnel", x: "этап", y: ["людей"] },
    compute: () => ({ rows: [["Визит", 12400], ["Заявка", 3100], ["Счёт", 1180], ["Оплата", 760]], keys: [{}, {}, {}, {}] }) },
};
const SPEC_NOTE: Record<string, string> = { "ed-funnel": "crm.leads" };

// --- контекст расчёта --------------------------------------------------------------------------
interface Bound { period: { start: string; end: string } | null; where: { column: string; values: Cell[] }[]; }
const periodOf = (d: Dashboard, t: Tile): { start: string; end: string } | null => {
  if (t.ignores.includes("period")) return null;
  const p = d.params.find((q) => q.name === (t.params.period ?? "period") && q.type === "date_range")?.value as { start: string; end: string } | undefined;
  return p && p.start && p.end ? { start: p.start, end: p.end } : null;
};
const rowMatches = (s: Sale, b: Bound, p: { start: string; end: string } | null) => (!p || (s.date >= p.start && s.date < p.end)) && b.where.every((w) => w.values.some((v) => COL(s, w.column) === v));

interface Meta { spec: string; dashboard: string; sales: Sale[]; keys: Record<string, Cell>[]; period: { start: string; end: string } | null; filters: string[]; res: Res }
const META = new Map<string, Meta>();

function reasonFor(ps: PState, spec: Spec): string | null {
  return spec.reads ? null : tr(ps, `Запрос плитки читает таблицу ${SPEC_NOTE[spec.id] ?? "другую"}, а не ${TABLE}: фильтр к ней не относится`, `The tile reads ${SPEC_NOTE[spec.id] ?? "another table"}, not ${TABLE}: the filter does not apply`);
}

function applyTile(ps: PState, d: Dashboard, t: Tile, live: Live | undefined): void {
  const spec = SPECS[t.stepId];
  if (t.kind === "title" || t.kind === "text" || !spec) return;
  const filters = d.filters ?? [];
  const where: Bound["where"] = [];
  const tf: TileFilter[] = [];
  const names: string[] = [];
  const reason = reasonFor(ps, spec);
  for (const f of filters) {
    if (f.values.length === 0) continue;
    const target = f.targets.find((x) => x.table === TABLE);
    if (!reason && target) { where.push({ column: target.column, values: f.values }); tf.push({ id: f.id, applied: true }); names.push(`${f.label}: ${f.values.map((v) => String(v ?? "—")).join(", ")}`); }
    else tf.push({ id: f.id, applied: false, reason: reason ?? tr(ps, `Фильтр «${f.label}» не относится к таблице ${TABLE}`, `The filter "${f.label}" does not apply to the table ${TABLE}`) });
  }
  let period = periodOf(d, t);
  // отбор щелчком: остальные плитки; дата — период
  let pickPeriod: { start: string; end: string } | null = null;
  const picks = (live?.picks ?? []).filter((p) => p.tile !== t.id);
  for (const p of picks) {
    const src = d.tiles.find((x) => x.id === p.tile);
    const ss = src ? SPECS[src.stepId] : undefined;
    const target = ss?.pick?.[p.column];
    if (!target) continue; // ошибка cannot_pick уже выдана при разборе
    if (reason) { tf.push({ id: "pick", applied: false, reason }); continue; }
    if (target === "date") { const [a, b] = String(p.value).includes("|") ? String(p.value).split("|") : [String(p.value), addMonths(String(p.value), 1)]; pickPeriod = { start: a!, end: b! }; names.push(`${a} — ${addDays(b!, -1)}`); }
    else { where.push({ column: target, values: [p.value] }); names.push(`${p.column}: ${String(p.value ?? "—")}`); }
    tf.push({ id: "pick", applied: true });
  }
  if (pickPeriod) period = period ? { start: pickPeriod.start > period.start ? pickPeriod.start : period.start, end: pickPeriod.end < period.end ? pickPeriod.end : period.end } : pickPeriod;
  // провал по дате
  const dr = live?.drill?.[t.id];
  let grain: Ctx["grain"] = (spec.columns("month")[0]?.dateStep as Ctx["grain"] | undefined) ?? "month";
  if (spec.id === "ed-month") grain = "month";
  if (dr && spec.id === "ed-month") { grain = dr.grain; period = { start: dr.start, end: dr.end }; t.drill = dr; }
  const b: Bound = { period, where };
  const rows = sales().filter((s) => rowMatches(s, b, period));
  const ck = `${spec.id}|${JSON.stringify([period, where, grain])}`;
  const cache = ((ps as PState & { edCache?: Map<string, Res> }).edCache ??= new Map());
  let res = cache.get(ck);
  const out = spec.compute(rows, { start: period?.start ?? DATA_FROM, end: period?.end ?? addDays(DATA_UNTIL, 1), grain });
  if (!res) {
    res = mkRes(ps, t.id + ":" + spec.id, "gen", spec.columns(grain), out.rows, out.rows.length, undefined, 40);
    cache.set(ck, res);
  }
  META.set(res.ref, { spec: spec.id, dashboard: d.id, sales: rows, keys: out.keys, period, filters: names, res });
  t.result = res.info;
  t.preview = Array.from({ length: Math.min(res.total, 12) }, (_, i) => res!.rowAt(i));
  t.filters = tf;
  t.chart = (t.view ?? stepChart(ps, t) ?? spec.chart) as Chart;
  t.state = "clean"; t.stale = false;
  t.comparison = t.compare ? compareFor(ps, spec, t, d, period, where) : null;
  if (!t.compare) delete t.comparison;
  if (!tf.length) delete t.filters;
}
const stepChart = (ps: PState, t: Tile): Chart | undefined => ps.analyses.find((a) => a.id === t.analysisId)?.steps.find((s) => s.id === t.stepId)?.chart;

/** Прошлый период: полные календарные месяцы сдвигаются на столько же месяцев, иначе на столько же дней. */
export function previousPeriod(p: { start: string; end: string }): { start: string; end: string } {
  const full = p.start.endsWith("-01") && p.end.endsWith("-01");
  if (full) { let n = 0; for (let c = p.start; c < p.end; c = addMonths(c, 1)) n++; return { start: addMonths(p.start, -n), end: p.start }; }
  const len = daysBetween(p.start, p.end);
  return { start: addDays(p.start, -len), end: p.start };
}

function compareFor(ps: PState, spec: Spec, t: Tile, d: Dashboard, period: { start: string; end: string } | null, where: Bound["where"]): Comparison {
  const cmp = t.compare!;
  const bad = (reason: string): Comparison => ({ with: cmp.with, label: "", base: null, display: "", delta: null, deltaDisplay: null, percent: null, reason, state: "not_checked" });
  const unit = spec.columns("month")[0]?.unit ?? "";
  const fm = (v: string) => formatDecimalString(v, lang(ps));
  const show = (c: Cell) => (c == null ? "" : `${fm(String(c))}${unit ? " " + unit : ""}`);
  void d;
  const cur = (spec.base ? spec.base(sales().filter((s) => rowMatches(s, { period, where }, period))) : null);
  if (cmp.with === "plan") {
    let base: string | null = null;
    if (cmp.plan && "value" in cmp.plan) base = cmp.plan.value;
    else if (cmp.plan && "stepId" in cmp.plan) {
      const ps2 = SPECS[cmp.plan.stepId];
      if (!ps2 || ps2.columns("month").length !== 1 || ps2.columns("month")[0]!.unit !== spec.columns("month")[0]!.unit) return bad(tr(ps, "Единицы плана и числа разные: сравнивать нельзя", "The plan and the number use different units: they cannot be compared"));
      base = String(ps2.base?.(sales().filter((s) => rowMatches(s, { period, where }, period))) ?? "");
    }
    if (base == null || cur == null) return bad(tr(ps, "План не задан", "No plan is set"));
    return numCmp(ps, "plan", tr(ps, "к плану", "to plan"), cur, base, show, unit, fm);
  }
  if (!period) return bad(tr(ps, "У плитки нет периода: сравнивать не с чем", "The tile has no period: nothing to compare with"));
  if (spec.agg === "none" && spec.id !== "ed-month") return bad(tr(ps, "Для этого вида сравнение не считается", "Comparison is not calculated for this chart"));
  let prev = cmp.with === "year" ? { start: addMonths(period.start, -12), end: addMonths(period.end, -12) } : previousPeriod(period);
  let partialDays: number | undefined;
  if (period.end > addDays(DATA_UNTIL, 1)) {
    partialDays = Math.max(1, daysBetween(period.start, addDays(DATA_UNTIL, 1)));
    prev = { start: prev.start, end: addDays(prev.start, partialDays) };
  }
  const prevRows = sales().filter((s) => rowMatches(s, { period: prev, where }, prev));
  if (spec.id === "ed-month") {
    // линия: значения прошлого периода по местам нынешнего
    const m = group(prevRows, (s) => monthStart(s.date));
    const pts = [...group(sales().filter((s) => rowMatches(s, { period, where }, period)), (s) => monthStart(s.date)).keys()].sort().map((k, i) => {
      const pk = addMonths(prev.start, i);
      const g = m.get(monthStart(pk));
      return { x: k as Cell, y: (g ? cents(sumBy(g, (s) => s.amount)) : null) as Cell };
    });
    return { with: cmp.with, label: tr(ps, cmp.with === "year" ? "к тому же периоду год назад" : "к прошлому периоду", cmp.with === "year" ? "to the same period a year ago" : "to the previous period"), base: null, display: "", delta: null, deltaDisplay: null, percent: null, period: prev, ...(partialDays ? { partialDays } : {}), reason: tr(ps, "Пунктиром показан прошлый период по местам нынешнего", "The dashed line is the previous period placed on the current one"), state: "clean", points: pts };
  }
  const base = spec.base?.(prevRows) ?? null;
  if (cur == null || base == null) return bad(tr(ps, "В прошлом периоде нет данных", "There is no data in the previous period"));
  const label = cmp.with === "year" ? tr(ps, `к ${fmtRu(prev.start)} — ${fmtRu(addDays(prev.end, -1))}`, `to ${prev.start} – ${addDays(prev.end, -1)}`) : tr(ps, `к ${fmtRu(prev.start)} — ${fmtRu(addDays(prev.end, -1))}`, `to ${prev.start} – ${addDays(prev.end, -1)}`);
  const c = numCmp(ps, cmp.with, label, cur, String(base), show, unit, fm);
  c.period = prev;
  if (partialDays) c.partialDays = partialDays;
  return c;
}
const fmtRu = (s: string) => `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}`;

function numCmp(ps: PState, with_: Comparison["with"], label: string, cur: Cell, base: string, show: (c: Cell) => string, unit: string, fm: (v: string) => string): Comparison {
  const c = Number(cur), b = Number(base), delta = c - b;
  const dec = (v: number) => (Number.isInteger(c) && Number.isInteger(b) ? String(v) : (Math.round(v * 100) / 100).toFixed(2));
  let percent: string | null = null, reason: string | undefined;
  if (b === 0) reason = tr(ps, "База равна нулю: процент не считается", "The base is zero: no percentage");
  else if (Math.sign(c) !== Math.sign(b) && c !== 0) reason = tr(ps, "Знак изменился: процент не считается", "The sign changed: no percentage");
  else percent = String(Math.round((delta / Math.abs(b)) * 1000) / 10);
  return { with: with_, label, base, display: show(base), delta: dec(delta), deltaDisplay: `${delta >= 0 ? "+" : "−"}${fm(dec(Math.abs(delta)))}${unit ? " " + unit : ""}`, percent, ...(reason ? { reason } : {}), state: "clean" };
}

// --- сборка ------------------------------------------------------------------------------------
export function stepOf(spec: Spec, ps: PState): Step {
  const s = mkStep(spec.id, spec.title, "sql", { sql: spec.sql, source: SOURCE, chart: spec.chart, author: "user" });
  const res = mkRes(ps, spec.id, "gen", spec.columns("month"), spec.compute(sales().filter((x) => x.date >= "2026-11-01" && x.date < "2026-12-01"), { start: "2026-11-01", end: "2026-12-01", grain: "month" }).rows);
  s.result = res.info; refreshStep(ps, s);
  return s;
}

/** Добавляет в проект анализ и дашборд «Продажи: редактор». */
export function seedEditor(ps: PState): void {
  const analysis: Analysis = { id: "ed", title: "Продажи: редактор", params: [{ name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } }], steps: Object.values(SPECS).map((sp) => stepOf(sp, ps)), state: "clean", stale: false, conversation: [] };
  syncAnalysis(analysis);
  ps.analyses.push(analysis);
  const mk = (id: string, stepId: string, title: string, at: Tile["at"], extra: Partial<Tile> = {}): Tile => ({ id, stepId, analysisId: "ed", title, at, params: { period: "period" }, ignores: [], chart: SPECS[stepId]!.chart, result: null, state: "clean", stale: false, preview: [], ...extra });
  const dash: Dashboard = {
    id: "ded", title: "Продажи: редактор", state: "clean", dataUntil: DATA_UNTIL, refreshedAt: now(),
    params: [{ name: "period", type: "date_range", value: { start: "2026-01-01", end: "2026-12-28", preset: "this_year" } }],
    filters: [],
    tiles: [
      mk("h1", "ed-total", "Продажи ноября", { x: 0, y: 0, w: 12, h: 1 }, { kind: "title", stepId: "", analysisId: "", text: "Продажи по филиалам и товарам" }),
      mk("k1", "ed-total", "Выручка", { x: 0, y: 3, w: 3, h: 2 }, { compare: { with: "year" } }),
      mk("k2", "ed-orders", "Продаж", { x: 3, y: 3, w: 3, h: 2 }, { compare: { with: "previous" } }),
      mk("k3", "ed-check", "Средний чек", { x: 6, y: 3, w: 3, h: 2 }, { compare: { with: "plan", plan: { value: "52000" } } }),
      mk("x1", "ed-total", "Заметка", { x: 0, y: 1, w: 12, h: 1 }, { kind: "text", stepId: "", analysisId: "", text: "Данные по **30 ноября**. Возвраты уже вычтены из выручки; сравнение с прошлым годом идёт за столько же дней." }),
      mk("m1", "ed-month", "Выручка по месяцам", { x: 0, y: 5, w: 6, h: 3 }, { compare: { with: "year" } }),
      mk("b1", "ed-branch", "Выручка по филиалам", { x: 6, y: 5, w: 6, h: 3 }, { view: { type: "bar", x: "филиал", y: ["выручка"], sort: "value_desc", look: { labels: "all", format: { scale: "million", decimals: 1 } } } }),
      mk("p1", "ed-product", "Товары", { x: 0, y: 8, w: 4, h: 3 }),
      mk("c1", "ed-country", "Страны", { x: 4, y: 8, w: 8, h: 3 }),
      mk("f1", "ed-funnel", "Воронка заявок", { x: 0, y: 11, w: 4, h: 3 }),
      mk("w1", "ed-wf", "От валовой к чистой", { x: 4, y: 11, w: 4, h: 3 }),
      mk("g1", "ed-hist", "Размер продажи", { x: 8, y: 11, w: 4, h: 3 }),
      mk("v1", "ed-matrix", "Товар и филиал", { x: 0, y: 14, w: 6, h: 3 }, { view: { type: "pivot", rows: ["товар"], cols: ["филиал"], y: ["выручка"], look: { shade: true, rules: [{ column: "выручка", op: "gt", value: "30000000", tone: "good" }, { column: "выручка", op: "lt", value: "10000000", tone: "warn" }] } } }),
      mk("m2", "ed-month", "Выручка и скидки", { x: 6, y: 14, w: 6, h: 3 }, { view: { type: "combo", x: "месяц", y: ["выручка"], lines: ["продаж"] } }),
      mk("u1", "ed-month", "Выручка и продажи по месяцам", { x: 0, y: 17, w: 12, h: 4 }, { view: { type: "line", x: "месяц", y: ["выручка", "продаж"] } }),
    ],
  };
  ps.dashboards.push(dash);
  recompute(ps, dash);
}

export function recompute(ps: PState, d: Dashboard, live?: Live): void {
  for (const t of d.tiles) applyTile(ps, d, t, live);
  d.state = d.tiles.some((t) => t.state === "blocked") ? "blocked" : "clean";
}

/** Скопировать дашборд с временным видом: отбор щелчком и провал, ничего не пишет. */
export function liveView(ps: PState, d: Dashboard, live: Live | undefined): Dashboard {
  const c = structuredClone(d);
  for (const p of live?.picks ?? []) {
    const src = c.tiles.find((x) => x.id === p.tile);
    const s = src ? SPECS[src.stepId] : undefined;
    const col = src?.chart && (src.view ?? src.chart);
    void col;
    if (!s || !s.pick?.[p.column]) throw err("cannot_pick", tr(ps, `Из какой колонки таблицы взято «${p.column}», узнать нельзя: оно посчитано или выведено выражением`, `Cannot tell which table column "${p.column}" comes from: it is calculated or an expression`));
  }
  recompute(ps, c, live);
  return c;
}

// --- методы -------------------------------------------------------------------------------------
export function presets(ps: PState): { presets: { id: Preset; start: string; end: string }[]; today: string } {
  void ps;
  const t = TODAY, tomorrow = addDays(t, 1);
  const ym = monthStart(t), qStart = trunc(t, "quarter"), yStart = t.slice(0, 4) + "-01-01";
  const list: [Preset, string, string][] = [
    ["today", t, tomorrow], ["yesterday", addDays(t, -1), t], ["last_7", addDays(t, -6), tomorrow], ["last_30", addDays(t, -29), tomorrow],
    ["this_month", ym, tomorrow], ["prev_month", addMonths(ym, -1), ym], ["this_quarter", qStart, tomorrow], ["prev_quarter", addMonths(qStart, -3), qStart],
    ["this_year", yStart, tomorrow], ["prev_year", addMonths(yStart, -12), yStart], ["last_12_months", addMonths(ym, -12), ym],
  ];
  return { presets: list.map(([id, start, end]) => ({ id, start, end })), today: t };
}
export function applyPresets(ps: PState, params: Param[]): Param[] {
  const pr = presets(ps).presets;
  return params.map((p) => { const v = p.value as { start: string; end: string; preset?: Preset }; if (p.type === "date_range" && v && typeof v === "object" && !Array.isArray(v) && v.preset) { const q = pr.find((x) => x.id === v.preset); if (q) return { ...p, value: { ...v, start: q.start, end: q.end } }; } return p; });
}

const FILTERABLE: { column: string; label: string }[] = [{ column: "branch", label: "Филиал" }, { column: "product", label: "Товар" }, { column: "country", label: "Страна" }];
export function filterColumns(ps: PState, d: Dashboard): { columns: FilterColumn[] } {
  void ps;
  const tiles = d.tiles.filter((t) => (t.kind ?? "step") === "step" && SPECS[t.stepId]?.reads).map((t) => t.id);
  return { columns: FILTERABLE.map((f) => ({ label: f.label, targets: [{ source: SOURCE, table: TABLE, column: f.column }] as FilterTarget[], distinct: new Set(sales().map((s) => COL(s, f.column))).size, tiles })) };
}
export function filterValues(target: FilterTarget, search?: string): FilterValues {
  if (target.table !== TABLE || !FILTERABLE.some((f) => f.column === target.column)) throw err("not_found", "Такой колонки нет");
  const m = new Map<Cell, number>();
  for (const s of sales()) { const v = COL(s, target.column); m.set(v, (m.get(v) ?? 0) + 1); }
  const q = (search ?? "").trim().toLowerCase();
  const list = [...m.entries()].filter(([v]) => !q || String(v ?? "").toLowerCase().includes(q)).sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0]))).map(([value, count]) => ({ value, count }));
  return { values: list.slice(0, 200), more: list.length > 200 };
}

export function pivot(ref: string, rowsBy: string[], colsBy: string[], value: string, get: (ref: string) => Res | undefined): Pivot {
  const res = get(ref); const meta = META.get(ref);
  if (!res) throw err("result_gone", "Результат больше не хранится");
  const ci = (n: string) => res.columns.findIndex((c) => c.name === n);
  const ri = rowsBy.map(ci), cj = colsBy.map(ci), vi = ci(value);
  if ([...ri, ...cj, vi].some((i) => i < 0)) throw err("bad_request", "Такой колонки нет в результате");
  const rk: Cell[][] = [], ck: Cell[][] = [];
  const seen = (list: Cell[][], k: Cell[]) => list.findIndex((x) => x.every((v, i) => v === k[i]));
  const data: { r: number; c: number; v: string; at: number }[] = [];
  for (let i = 0; i < res.total; i++) {
    const row = res.rowAt(i);
    const a = ri.map((x) => row[x] ?? null), b = cj.map((x) => row[x] ?? null);
    let r = seen(rk, a); if (r < 0) { rk.push(a); r = rk.length - 1; }
    let c = seen(ck, b); if (c < 0) { ck.push(b); c = ck.length - 1; }
    data.push({ r, c, v: String(row[vi] ?? ""), at: i });
  }
  const cells: (Cell | null)[][] = rk.map(() => ck.map(() => null)), at: (number | null)[][] = rk.map(() => ck.map(() => null));
  for (const d of data) { cells[d.r]![d.c] = d.v; at[d.r]![d.c] = d.at; }
  const col = res.columns[vi]!;
  const nameFull = rowsBy.length + colsBy.length === res.columns.length - 1; // все ключи группировки названы
  const sumOk = col.additive === true && nameFull && !res.info.truncated && !!col.unit;
  const totalOf = (xs: (Cell | null)[]) => { let t = 0; for (const x of xs) t += Math.round(Number(x ?? 0) * 100); return cents(t); };
  const totals = sumOk ? { rows: cells.map((r) => totalOf(r)), cols: ck.map((_, j) => totalOf(cells.map((r) => r[j]!))), grand: totalOf(cells.flat()) } : null;
  void meta;
  return { rows: rk, cols: ck, cells, at, totals, ...(totals ? {} : { totalsReason: !col.additive ? "Это не сумма и не число строк: итог по столбцам и строкам был бы неверным" : !nameFull ? "В запросе есть ключи группировки, которых нет в строках и столбцах: итог был бы неверным" : "Результат обрезан или единица не одна: итог был бы неверным" }), more: false };
}

export function bins(ref: string, column: string, n: number | undefined, get: (ref: string) => Res | undefined): Bins {
  const res = get(ref);
  if (!res) throw err("result_gone", "Результат больше не хранится");
  const ci = res.columns.findIndex((c) => c.name === column);
  if (ci < 0) throw err("bad_request", "Такой колонки нет в результате");
  const vals: number[] = []; let nulls = 0;
  for (let i = 0; i < res.total; i++) { const v = res.rowAt(i)[ci]; if (v == null || v === "") nulls++; else vals.push(Number(v)); }
  const count = Math.max(5, Math.min(50, n ?? 10));
  if (vals.length === 0) return { edges: [], counts: [], nulls, total: res.total, truncated: res.info.truncated };
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const raw = (hi - lo || 1) / count, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= raw)!;
  const start = Math.floor(lo / step) * step, k = Math.max(1, Math.ceil((hi - start) / step + 1e-9));
  const edges = Array.from({ length: k + 1 }, (_, i) => String(+(start + i * step).toFixed(6)));
  const counts = Array.from({ length: k }, () => 0);
  for (const v of vals) counts[Math.min(k - 1, Math.floor((v - start) / step + 1e-12))]!++;
  return { edges, counts, nulls, total: res.total, truncated: res.info.truncated };
}

/** Водопад по результату: слагаемые, итог (из строки данных или посчитанный) и сверка. */
export function waterfall(ref: string, x: string, value: string, total: string | undefined, get: (ref: string) => Res | undefined): Waterfall {
  const res = get(ref);
  if (!res) throw err("result_gone", "Результат больше не хранится");
  const xi = res.columns.findIndex((c) => c.name === x), vi = res.columns.findIndex((c) => c.name === value);
  if (xi < 0 || vi < 0) throw err("bad_request", "Такой колонки нет в результате");
  const steps: Waterfall["steps"] = []; let totalAt: number | undefined, expected: string | null = null;
  for (let i = 0; i < res.total; i++) {
    const row = res.rowAt(i);
    if (total != null && String(row[xi]) === total) { totalAt = i; expected = String(row[vi]); continue; }
    steps.push({ label: row[xi] ?? null, value: row[vi] ?? null, at: i });
  }
  const cents2 = (s: string) => Math.round(Number(s) * 100);
  const sum = steps.reduce((a, s) => a + cents2(String(s.value ?? 0)), 0);
  const sumS = cents(sum);
  const from = expected != null ? "data" : "computed";
  const tot = expected ?? sumS;
  const diff = cents(cents2(tot) - sum);
  return { steps, total: tot, totalFrom: from, ...(totalAt != null ? { totalAt } : {}), check: expected != null ? { expected, sum: sumS, diff, ok: cents2(expected) === sum } : null, truncated: res.info.truncated, more: false };
}

export function rowsBehind(ref: string, column: string, row: number, limit: number | undefined): RowsBehind {
  const m = META.get(ref);
  if (!m) throw err("cannot_open_rows", "Для этого результата строки открыть нельзя", { hint: "Результат не построен по таблице напрямую." });
  const spec = SPECS[m.spec]!;
  const key = m.keys[row] ?? {};
  let list = m.sales;
  for (const [c, v] of Object.entries(key)) {
    if (c === "date") { const [a, b] = String(v).split("|"); list = list.filter((s) => s.date >= a! && s.date < b!); } else list = list.filter((s) => COL(s, c) === v);
  }
  const ci = spec.columns("month").findIndex((c) => c.name === column);
  const col = spec.columns("month")[ci];
  if (!col) throw err("bad_request", "Такой колонки нет");
  const columns: ResultColumn[] = [rc("date", "date"), rc("branch", "text"), rc("product", "text"), rc("country", "text"), rc("amount", "decimal", "₸", { additive: true }), rc("qty", "integer")];
  const lim = limit ?? 200;
  const rows = list.slice(0, lim).map((s) => [s.date, s.branch, s.product, s.country, cents(s.amount), s.qty] as Cell[]);
  const number = m.res.rowAt(row)[ci];
  let check: RowsBehind["check"] = null, checkNote: string | undefined;
  if (spec.id === "ed-wf") throw err("cannot_open_rows", "Строка собрана из нескольких запросов: открыть строки нельзя", { hint: "Откройте шаг и посмотрите запросы по отдельности." });
  if (col.additive && col.unit === "₸") { const s = cents(sumBy(list, (x) => x.amount)); check = { kind: "sum", number: String(number), rows: s, ok: Number(s) === Number(number) }; }
  else if (col.additive && col.unit === "шт") { check = { kind: "count", number: String(number), rows: String(list.length), ok: list.length === Number(number) }; }
  else checkNote = "Среднее строками не сверяется: сверка есть только у суммы и числа строк";
  return { columns, rows, more: list.length > lim, total: list.length, check, ...(checkNote ? { checkNote } : {}) };
}

export function passportOf(_ps: PState, ref: string, column: string, row: number | undefined): unknown | null {
  const m = META.get(ref);
  if (!m) return null;
  const spec = SPECS[m.spec]!;
  const res = m.res;
  const ci = res.columns.findIndex((c) => c.name === column);
  if (ci < 0 || row === undefined || row >= res.total) return null;
  const value = res.rowAt(row)[ci] ?? null;
  const key = Object.values(m.keys[row] ?? {}).filter((v) => v != null && !String(v).includes("|")).join(", ");
  const unit = res.columns[ci]!.unit;
  return {
    value, display: value == null ? "" : `${value}${unit ? " " + unit : ""}`, title: `${column}${key ? ", " + key : ""}`, state: "clean", verdict: "Можно верить: предположений в расчёте нет, важные проверки пройдены.",
    unit, source: "Продажи", executedAt: res.info.executedAt, dataUntil: DATA_UNTIL, period: m.period ? { column: "date", start: m.period.start, end: m.period.end } : null,
    reading: spec.agg === "count" ? "количество строк продаж" : `${column} по таблице sales`, filters: ["не возвраты", ...m.filters], tables: spec.reads ? [TABLE] : ["crm.leads"], assumptions: [], knowledge: [], findings: [], accepted: [],
    sql: spec.sql, stepId: spec.id, truncated: false, stale: false,
  };
}
export const isEditorRef = (ref: string): boolean => META.has(ref);
export const editorInfo = (ref: string): ResultInfo | null => META.get(ref)?.res.info ?? null;
export type { DashFilter, DrillRef };

// шаг анализа «Продажи: редактор» можно запустить заново: тот же расчёт за период анализа
import { hooks } from "./engine";
hooks.exec = (ps, step) => {
  const spec = SPECS[step.id];
  if (!spec || step.source !== SOURCE) return null;
  const a = ps.analyses.find((x) => x.steps.some((y) => y.id === step.id));
  const pr = a?.params.find((q) => q.type === "date_range")?.value as { start: string; end: string } | undefined;
  const rows = sales().filter((x) => !pr || (x.date >= pr.start && x.date < pr.end));
  return mkRes(ps, step.id, "gen", spec.columns("month"), spec.compute(rows, { start: pr?.start ?? DATA_FROM, end: pr?.end ?? DATA_UNTIL, grain: "month" }).rows);
};

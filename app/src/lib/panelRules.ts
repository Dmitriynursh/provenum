// Правила панели настройки графика: что доступно, чем заполнить при смене вида, почему недоступное недоступно.
// Чистые функции: одна и та же логика для шага анализа и плитки дашборда.
import type { Chart, ChartType, ResultColumn } from "../api/types";
import { isNumericType } from "./format";
import { percentAllowed, sortAvailability, unitEditable, ZERO_BASED } from "./look";
import { mixedUnits, resolveColumns } from "./chartOption";

/** Величина для карты: сами широта и долгота не показатель, размер кружка по ним ничего не значит. */
export function mapValue(chart: Chart, cols: ResultColumn[]): string[] {
  const free = cols.filter((c) => isNumericType(c.type) && c.name !== chart.lat && c.name !== chart.lon).map((c) => c.name);
  const kept = chart.y.filter((n) => free.includes(n)).slice(0, 1);
  return kept.length ? kept : free.length ? free.slice(0, 1) : chart.y; // кроме координат чисел нет: карта рисует кружки одного размера
}

export const CHART_TYPES: ChartType[] = ["number", "line", "bar", "stacked", "area", "scatter", "pie", "combo", "funnel", "waterfall", "histogram", "map", "heat", "pivot", "table"];

const nums = (cols: ResultColumn[]) => cols.filter((c) => isNumericType(c.type));
const texts = (cols: ResultColumn[]) => cols.filter((c) => !isNumericType(c.type));
const GEO_LAT = /^(lat|latitude|широта)$/i, GEO_LON = /^(lon|lng|long|longitude|долгота)$/i;
export const findLatLon = (cols: ResultColumn[]): { lat?: string; lon?: string } => ({ lat: cols.find((c) => isNumericType(c.type) && GEO_LAT.test(c.name))?.name, lon: cols.find((c) => isNumericType(c.type) && GEO_LON.test(c.name))?.name });

/** Можно ли выбрать вид; нет — ключ причины для человека. */
export function typeAvailability(type: ChartType, cols: ResultColumn[]): { ok: boolean; why?: "needs_two_numbers" | "needs_number" | "needs_text_and_number" | "needs_place" | "needs_two_texts" | "needs_one_row" } {
  const n = nums(cols).length, x = texts(cols).length;
  switch (type) {
    case "combo": return n >= 2 ? { ok: true } : { ok: false, why: "needs_two_numbers" };
    case "scatter": return n >= 2 ? { ok: true } : { ok: false, why: "needs_two_numbers" };
    case "funnel": case "waterfall": case "pie": return n >= 1 && cols.length >= 2 ? { ok: true } : { ok: false, why: "needs_text_and_number" };
    case "histogram": return n >= 1 ? { ok: true } : { ok: false, why: "needs_number" };
    case "map": { const g = findLatLon(cols); return x >= 1 || (g.lat && g.lon) ? { ok: true } : { ok: false, why: "needs_place" }; }
    case "pivot": return x >= 2 && n >= 1 ? { ok: true } : { ok: false, why: "needs_two_texts" };
    case "number": return n >= 1 ? { ok: true } : { ok: false, why: "needs_number" };
    default: return { ok: true };
  }
}

/** Настройка при смене вида: пустые поля заполняются разумно, вид оформления сохраняется. */
export function switchType(chart: Chart, type: ChartType, cols: ResultColumn[]): Chart {
  const n = nums(cols), x = texts(cols);
  const first = (chart.x && cols.some((c) => c.name === chart.x) ? chart.x : (x[0] ?? cols[0])?.name) as string | undefined;
  const keepY = chart.y.filter((y) => n.some((c) => c.name === y));
  const y = keepY.length ? keepY : n[0] ? [n[0].name] : [];
  const next: Chart = { ...chart, type, x: first, y };
  delete next.lines; delete next.total; delete next.bins; delete next.place; delete next.lat; delete next.lon; delete next.rows; delete next.cols;
  if (type === "combo") { const second = n.find((c) => !y.includes(c.name)); next.y = y.slice(0, 1); if (second) next.lines = [second.name]; }
  if (type === "funnel" || type === "waterfall") next.y = y.slice(0, 1);
  if (type === "histogram") { next.y = y.slice(0, 1); delete next.x; }
  if (type === "map") { const g = findLatLon(cols); if (g.lat && g.lon) { next.lat = g.lat; next.lon = g.lon; } else if (x[0]) next.place = x[0].name; next.y = mapValue(next, cols); }
  if (type === "pivot") { next.rows = x[0] ? [x[0].name] : []; next.cols = x[1] ? [x[1].name] : []; next.y = y.slice(0, 1); delete next.x; }
  if (type === "number") { next.y = y.slice(0, 1); delete next.x; }
  if (ZERO_BASED.includes(type) && next.look && (Number(next.look.yMin ?? 0) > 0 || Number(next.look.yMax ?? 0) < 0)) { // граница, верная для линии, у столбцов не принимается
    next.look = { ...next.look };
    if (Number(next.look.yMin ?? 0) > 0) delete next.look.yMin;
    if (Number(next.look.yMax ?? 0) < 0) delete next.look.yMax;
  }
  if (type !== "bar" && type !== "stacked" && next.look?.horizontal) next.look = { ...next.look, horizontal: undefined };
  return next;
}

export interface PlanStep { analysisId: string; stepId: string; column: string; label: string; unit: string | null; ok: boolean; why?: "noResult" | "notSingle" | "notNumber" | "unit" }

/** Шаги, которые можно взять планом: одна строка, одна числовая колонка, та же единица, что у числа. Остальные остаются в списке с причиной. */
export function planSteps(analyses: { id: string; title: string; steps: { id: string; title: string; kind: string; result: { rows: number; columns: ResultColumn[] } | null }[] }[], unit: string | null, self?: { analysisId: string; stepId: string }): PlanStep[] {
  const out: PlanStep[] = [];
  for (const a of analyses) for (const s of a.steps) {
    if (s.kind !== "sql") continue;
    if (self && self.analysisId === a.id && self.stepId === s.id) continue; // сам с собой не сравнивают
    const label = `${s.title} (${a.title})`;
    const col = s.result?.columns[0];
    if (!s.result) { out.push({ analysisId: a.id, stepId: s.id, column: "", label, unit: null, ok: false, why: "noResult" }); continue; }
    if (s.result.rows !== 1 || s.result.columns.length !== 1) { out.push({ analysisId: a.id, stepId: s.id, column: col?.name ?? "", label, unit: col?.unit ?? null, ok: false, why: "notSingle" }); continue; }
    if (!isNumericType(col!.type)) { out.push({ analysisId: a.id, stepId: s.id, column: col!.name, label, unit: col!.unit, ok: false, why: "notNumber" }); continue; }
    if ((col!.unit ?? "") !== (unit ?? "")) { out.push({ analysisId: a.id, stepId: s.id, column: col!.name, label, unit: col!.unit, ok: false, why: "unit" }); continue; }
    out.push({ analysisId: a.id, stepId: s.id, column: col!.name, label, unit: col!.unit, ok: true });
  }
  return out.sort((x, y) => Number(y.ok) - Number(x.ok));
}

export interface Avail { ok: boolean; why?: string }
/** Что в панели недоступно сейчас и почему (ключи i18n ed.why.*). */
export function availability(chart: Chart, cols: ResultColumn[]) {
  const r = resolveColumns(chart, cols);
  const unit = cols[r.y[0] ?? 0]?.unit ?? null;
  const ycol = cols[r.y[0] ?? 0];
  const sort = sortAvailability(chart, cols, r.x);
  const sortable: Avail = sort.value ? { ok: true } : { ok: false, why: sort.why === "time" ? "sortTime" : sort.why === "single" ? "sortOrder" : "sortLine" };
  const canOther: Avail = !chart.limit ? { ok: false, why: "otherNoLimit" } : !ycol?.additive ? { ok: false, why: "otherNotAdditive" } : mixedUnits(chart, cols) ? { ok: false, why: "otherUnits" } : { ok: true };
  const horizontal: Avail = chart.type === "bar" || chart.type === "stacked" ? { ok: true } : { ok: false, why: "horizontalOnlyBars" };
  const percent: Avail = percentAllowed(unit) ? { ok: true } : { ok: false, why: unit === "%" ? "percentAlready" : "percentUnit" };
  const unitEdit: Avail = unitEditable(unit) ? { ok: true } : { ok: false, why: "unitKnown" };
  const zero = ZERO_BASED.includes(chart.type);
  const multi = chart.type !== "number" && chart.type !== "table";
  return { sortable, canOther, horizontal, percent, unitEdit, zero, multi, unit };
}

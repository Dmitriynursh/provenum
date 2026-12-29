// Оформление графика (Chart.look): чистые функции без экрана. Один код на экране и в выгрузке.
// Главное правило: вид не меняет число. Здесь считается только то, как число показать.
import type { Cell, Chart, ChartType, ColorKey, ColorRule, Look, NumberFormat, ResultColumn } from "../api/types";
import type { ChartTheme } from "./style";
import { formatDateValue, formatDecimalString, tidyDecimal, isNumericType, roundDecimal, splitDecimal, type Lang } from "./format";

// --- цвета ----------------------------------------------------------------

export const COLOR_KEYS: ColorKey[] = ["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8"];
/**
 * Свой набор у каждого стиля; c1 совпадает с --s1 этого стиля. Наборы проверены скриптом validate_palette.js (навык dataviz) на подложке плитки:
 * #ffffff у «Сигнала» и «Полосы», #1d1b19 у «Ночи». Порядок подобран перебором: у соседних пар при любом виде цветового зрения (включая тританопию)
 * ΔE не меньше 10,4, при обычном зрении не меньше 18,3, контраст с подложкой у всех не меньше 3:1.
 * hero — главная плитка «Сигнала» на сплошном синем #2b43e6: первый ряд белый, соседние пары различаются не меньше чем на 10,9.
 */
export const PALETTE: Record<ChartTheme, string[]> = {
  signal: ["#2b43e6", "#e8622a", "#009e86", "#8a3fd1", "#b38600", "#1486b8", "#9a5a1e", "#e0579b"],
  night: ["#7b8cff", "#e0703a", "#1fa58a", "#c79210", "#a06be8", "#d0607a", "#2a9fd0", "#86a03a"],
  polosa: ["#d43a1c", "#1f5fd0", "#c08a00", "#0f93b8", "#9a5a1e", "#7a45c8", "#d0508f", "#5d8a1f"],
  hero: ["#ffffff", "#ffb3dd", "#c8e86b", "#8fd3ff", "#ffc53d", "#7be0cf", "#f0a35c", "#d9c2ff"],
};
/** Готовые наборы: с какого цвета начинать. Первый — как у стиля. */
export const PALETTE_SETS: ColorKey[][] = [["c1", "c2", "c3", "c4"], ["c3", "c1", "c2", "c5"], ["c2", "c3", "c1", "c6"], ["c4", "c3", "c2", "c1"], ["c6", "c5", "c7", "c1"]];
export const colorHex = (key: ColorKey, theme: ChartTheme): string => PALETTE[theme][COLOR_KEYS.indexOf(key)] ?? PALETTE[theme][0]!;

const hash = (s: string): number => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; };

/**
 * Цвет закреплён за значением ряда, а не за его местом в ответе: отбор или другой порядок не перекрашивают остальных.
 * Назначенное человеком берётся как есть; остальным место в наборе даёт значение (хэш), при совпадении
 * позднее по алфавиту значение сдвигается на свободное. Пока значения не сталкиваются, цвет не зависит от соседей.
 * first — первая колонка-ряд (не значение из данных): ей достаётся c1.
 */
export function assignColors(values: string[], assigned?: Record<string, ColorKey>, first?: string): Record<string, ColorKey> {
  const out: Record<string, ColorKey> = {};
  const used = new Set<ColorKey>();
  for (const v of values) { const k = assigned?.[v]; if (k) { out[v] = k; used.add(k); } }
  // колонки-ряды стоят в порядке, который задал человек и который отбор не меняет: первая берёт основной цвет, если он свободен
  if (first && !out[first] && !used.has("c1")) { out[first] = "c1"; used.add("c1"); }
  const rest = [...new Set(values.filter((v) => !out[v]))].sort((a, b) => hash(a) - hash(b) || (a < b ? -1 : 1));
  for (const v of rest) {
    let i = hash(v) % COLOR_KEYS.length;
    for (let n = 0; n < COLOR_KEYS.length && used.has(COLOR_KEYS[i]!) && used.size < COLOR_KEYS.length; n++) i = (i + 1) % COLOR_KEYS.length;
    out[v] = COLOR_KEYS[i]!;
    used.add(COLOR_KEYS[i]!);
  }
  return out;
}

// --- десятичные строки ------------------------------------------------------

/** Сдвиг десятичной точки: shiftDecimal("0.125", 2) = "12.5". Без Number. */
export function shiftDecimal(s: string, k: number): string {
  const p = splitDecimal(s);
  if (!p) return s;
  let int = p.int, frac = p.frac;
  if (k > 0) { frac = frac.padEnd(k, "0"); int += frac.slice(0, k); frac = frac.slice(k); }
  else if (k < 0) { int = int.padStart(-k + 1, "0"); frac = int.slice(int.length + k) + frac; int = int.slice(0, int.length + k); }
  int = int.replace(/^0+(?=\d)/, "") || "0";
  frac = frac.replace(/0+$/, "");
  return (p.neg ? "-" : "") + int + (frac ? "." + frac : "");
}

/** Сумма десятичных строк без потери знаков. */
export function sumDecimals(list: string[]): string {
  let scale = 0;
  const parts = list.map((s) => splitDecimal(s)).filter((p): p is NonNullable<typeof p> => !!p);
  for (const p of parts) scale = Math.max(scale, p.frac.length);
  let total = 0n;
  for (const p of parts) { const v = BigInt(p.int + p.frac.padEnd(scale, "0")); total += p.neg ? -v : v; }
  const neg = total < 0n;
  const digits = (neg ? -total : total).toString().padStart(scale + 1, "0");
  const int = digits.slice(0, digits.length - scale), frac = digits.slice(digits.length - scale).replace(/0+$/, "");
  return (neg ? "-" : "") + int + (frac ? "." + frac : "");
}

/** Разность a − b десятичных строк. */
export const subDecimals = (a: string, b: string): string => sumDecimals([a, b.startsWith("-") ? b.slice(1) : "-" + b]);

export const toDecimal = (c: Cell | undefined): string | null => (c == null || c === "" || typeof c === "boolean" ? null : /^\s*[+-]?\d+(\.\d+)?\s*$/.test(String(c)) ? String(c).trim().replace(/^\+/, "") : Number.isFinite(Number(c)) ? String(Number(c)) : null);

// --- формат числа -----------------------------------------------------------

const SCALE_K: Record<string, number> = { thousand: 3, million: 6, billion: 9 };
const SUF: Record<Lang, Record<string, string>> = {
  ru: { thousand: " тыс.", million: " млн", billion: " млрд" },
  en: { thousand: "K", million: "M", billion: "B" },
};
const SHARE_UNITS = /^(доля|доли|share|fraction|ratio)$/i;

/** Проценты как показ доли: допускаются, если единица неизвестна или это доля. Если значения уже в процентах, повторно не умножаем. */
export function percentAllowed(unit: string | null | undefined): boolean {
  const u = (unit ?? "").trim();
  return u === "" || SHARE_UNITS.test(u);
}
/** Свою единицу можно написать только там, где ядро её не знает. */
export const unitEditable = (unit: string | null | undefined): boolean => !(unit ?? "").trim();
/** Единица, которую показываем: знание важнее слов человека. */
export const unitShown = (unit: string | null | undefined, fmt?: NumberFormat): string => ((unit ?? "").trim() || (fmt?.unit ?? "").trim());

export interface Shown { short: string; full: string; unit: string }

/**
 * Показ числа по формату вида. full — полное число без сокращений и округления (его видят в подсказке и паспорте).
 * Число не меняется: меняется только запись.
 */
export function formatLook(v: Cell | undefined, unit: string | null | undefined, fmt: NumberFormat | undefined, lang: Lang): Shown {
  const un = unitShown(unit, fmt);
  const d = toDecimal(v);
  if (d == null) return { short: v == null ? "" : String(v), full: v == null ? "" : String(v), unit: un };
  const full = formatDecimalString(d, lang);
  const pct = !!fmt?.percent && percentAllowed(unit);
  let x = pct ? shiftDecimal(d, 2) : d;
  let suffix = "";
  const scale = fmt?.scale ?? (pct ? "none" : "none");
  if (scale === "auto") {
    const p = splitDecimal(x)!;
    const len = p.int.replace(/^0+(?=\d)/, "").length;
    const k = len > 9 ? "billion" : len > 6 ? "million" : len > 4 ? "thousand" : "";
    if (k) { x = shiftDecimal(x, -SCALE_K[k]!); suffix = SUF[lang][k]!; }
  } else if (scale !== "none" && SCALE_K[scale]) { x = shiftDecimal(x, -SCALE_K[scale]!); suffix = SUF[lang][scale]!; }
  const dec = fmt?.decimals;
  let body: string;
  if (dec != null) {
    const p = splitDecimal(x)!;
    const r = roundDecimal(p, dec);
    const frac = r.frac.padEnd(dec, "0");
    body = formatDecimalString((p.neg ? "-" : "") + r.int + (dec ? "." + frac : ""), lang);
  } else body = scale === "auto" && suffix ? formatDecimalString(x, lang, 1) : tidyDecimal(x, lang);
  if (/^[\u2212-]0([.,]0*)?$/.test(body)) body = body.replace(/^[\u2212-]/, ""); // «−0» не пишем
  const pctMark = pct ? (lang === "ru" ? "\u00a0%" : "%") : "";
  return { short: body + suffix + pctMark, full: pct ? `${full} → ${formatDecimalString(shiftDecimal(d, 2), lang)}${pctMark}` : full, unit: pct ? "" : un };
}

/** Короткая запись числа для подписи на графике и оси. */
export const labelText = (v: Cell | undefined, unit: string | null | undefined, fmt: NumberFormat | undefined, lang: Lang): string => formatLook(v, unit, fmt?.scale ? fmt : { ...fmt, scale: fmt?.scale ?? "auto" }, lang).short;

// --- оси ------------------------------------------------------------------

/** Виды, у которых ноль на оси значений обязателен: длина столбца значит величину. */
export const ZERO_BASED: ChartType[] = ["bar", "stacked", "area", "waterfall", "histogram", "combo", "funnel"];

export interface AxisPlan { min?: number; max?: number; notZero: boolean; clipped: boolean; rejected: ("min" | "max")[] }

/** Границы оси: что принято, что нет, и какие пометки обязательны под графиком. */
export function planAxis(type: ChartType, look: Look | undefined, data: number[]): AxisPlan {
  const lo = look?.yMin != null && look.yMin !== "" ? Number(look.yMin) : NaN;
  const hi = look?.yMax != null && look.yMax !== "" ? Number(look.yMax) : NaN;
  const rejected: ("min" | "max")[] = [];
  let min = Number.isFinite(lo) ? lo : undefined, max = Number.isFinite(hi) ? hi : undefined;
  if (ZERO_BASED.includes(type)) {
    if (min != null && min > 0) { min = undefined; rejected.push("min"); }
    if (max != null && max < 0) { max = undefined; rejected.push("max"); }
  }
  if (min != null && max != null && min >= max) { min = undefined; max = undefined; rejected.push("min", "max"); }
  const fin = data.filter((v) => Number.isFinite(v));
  const clipped = fin.some((v) => (min != null && v < min) || (max != null && v > max));
  return { min, max, notZero: min != null && min > 0, clipped, rejected };
}

// --- порядок, предел, «Прочее» --------------------------------------------------

export type SortKey = "query" | "value_desc" | "value_asc" | "label";
export const SORT_KEYS: SortKey[] = ["query", "value_desc", "value_asc", "label"];
export const normSort = (s: string | undefined): SortKey => (SORT_KEYS.includes(s as SortKey) ? (s as SortKey) : "query");

/** Для дат, чисел по оси и линии сортировка по значению недоступна: порядок времени не меняем. */
export function sortAvailability(chart: Chart, columns: ResultColumn[], xi: number): { value: boolean; label: boolean; why?: "time" | "line" | "single" } {
  const xt = columns[xi]?.type;
  if (chart.type === "line" || chart.type === "area" || chart.type === "scatter" || chart.type === "heat" || chart.type === "pivot" || chart.type === "table" || chart.type === "number" || chart.type === "histogram" || chart.type === "map") return { value: false, label: false, why: "line" };
  if (chart.type === "waterfall" || chart.type === "funnel") return { value: false, label: false, why: "single" };
  if (xt === "date" || xt === "datetime" || (xt && isNumericType(xt))) return { value: false, label: false, why: "time" };
  return { value: true, label: true };
}

export const OTHER = "\u0000other"; // служебный ключ строки «Прочее»

export interface Arranged { rows: Cell[][]; order: number[]; hidden: number; other: { value: string; count: number } | null; otherWhy?: "not_additive" | "units" | "no_limit" | "partial" }

/**
 * Сортировка, затем предел «не больше N» и «Прочее» (сумма остальных). «Прочее» только для складываемых величин одной единицы.
 * order — номера строк исходного результата для строк после сортировки (паспорт числа берёт строку по номеру).
 */
export function arrange(rows: Cell[][], opt: { x: number; y: number; sort: SortKey; limit?: number; other?: boolean; additive?: boolean; mixedUnits?: boolean; xLabel?: (c: Cell | undefined) => string; sortable?: boolean }): Arranged {
  const idx = rows.map((_, i) => i);
  const num = (i: number) => Number(rows[i]![opt.y]);
  if (opt.sortable !== false) {
    if (opt.sort === "value_desc") idx.sort((a, b) => (num(b) || 0) - (num(a) || 0) || a - b);
    else if (opt.sort === "value_asc") idx.sort((a, b) => (num(a) || 0) - (num(b) || 0) || a - b);
    else if (opt.sort === "label") { const l = (i: number) => (opt.xLabel ? opt.xLabel(rows[i]![opt.x]) : String(rows[i]![opt.x] ?? "")); idx.sort((a, b) => l(a).localeCompare(l(b), "ru", { numeric: true }) || a - b); }
  }
  const lim = opt.limit && opt.limit > 0 ? Math.floor(opt.limit) : undefined;
  if (!lim || idx.length <= lim) return { rows: idx.map((i) => rows[i]!), order: idx, hidden: 0, other: null, otherWhy: opt.other && !lim ? "no_limit" : undefined };
  const keep = idx.slice(0, lim), rest = idx.slice(lim);
  let other: Arranged["other"] = null, otherWhy: Arranged["otherWhy"];
  if (opt.other) {
    if (!opt.additive) otherWhy = "not_additive"; else if (opt.mixedUnits) otherWhy = "units";
    else {
      const values = rest.map((i) => toDecimal(rows[i]![opt.y])).filter((v): v is string => v != null);
      other = { value: sumDecimals(values), count: rest.length };
    }
  }
  return { rows: keep.map((i) => rows[i]!), order: keep, hidden: other ? 0 : rest.length, other, otherWhy };
}

// --- подписи значений и легенда ---------------------------------------------------

/** Какие точки подписать: none — никакие, last — последняя, all — все, что помещаются (иначе каждая k-я без наложений). */
export function labelPlan(mode: Look["labels"], n: number, widthPx: number, slotPx = 44): { show: boolean[]; thinned: boolean } {
  const show = Array.from({ length: n }, () => false);
  if (!mode || mode === "none" || n === 0) return { show, thinned: false };
  if (mode === "last") { show[n - 1] = true; return { show, thinned: false }; }
  const fit = Math.max(1, Math.floor(widthPx / slotPx));
  if (n <= fit) { show.fill(true); return { show, thinned: false }; }
  const k = Math.ceil(n / fit);
  for (let i = n - 1; i >= 0; i -= k) show[i] = true; // от последней: конец периода виден всегда
  return { show, thinned: true };
}

export type LegendPos = "bottom" | "right" | "none";
/** Легенда: один ряд — нет; несколько — снизу (авто). Справа в узком месте не ставим. */
export function legendPlan(look: Look | undefined, series: number, widthPx: number): LegendPos {
  const l = look?.legend ?? "auto";
  if (l === "none") return "none";
  if (series < 2) return "none";
  if (l === "right") return widthPx >= 420 ? "right" : "bottom";
  return "bottom";
}

// --- цель -------------------------------------------------------------------

export interface GoalInfo { value: string; label: string; deviation: string | null; percent: string | null }
/** Цель и отклонение числа от неё. Процент от цели не считаем при нуле. */
export function goalInfo(look: Look | undefined, value: Cell | undefined): GoalInfo | null {
  const g = look?.goal;
  if (!g || !toDecimal(g.value)) return null;
  const v = toDecimal(value);
  const dev = v == null ? null : subDecimals(v, g.value);
  const base = Number(g.value);
  const percent = dev != null && base !== 0 ? String(Math.round((Number(dev) / Math.abs(base)) * 1000) / 10) : null;
  return { value: g.value, label: g.label?.trim() ?? "", deviation: dev, percent };
}

// --- правила раскраски ----------------------------------------------------------

export type Tone = ColorRule["tone"];
export const TONE_ICON: Record<Tone, string> = { good: "▲", warn: "●", bad: "▼", accent: "◆" };

export function ruleMatches(r: ColorRule, v: Cell | undefined): boolean {
  const d = toDecimal(v);
  if (d == null) return false;
  const x = Number(d), a = Number(r.value), b = Number(r.to ?? "");
  if (!Number.isFinite(a)) return false;
  switch (r.op) {
    case "gt": return x > a;
    case "gte": return x >= a;
    case "lt": return x < a;
    case "lte": return x <= a;
    case "between": return Number.isFinite(b) && x >= Math.min(a, b) && x <= Math.max(a, b);
  }
}
/** Первое сработавшее правило для колонки: цвет и значок (не только цвет). */
export function ruleFor(rules: ColorRule[] | undefined, column: string, v: Cell | undefined): { tone: Tone; icon: string; rule: ColorRule } | null {
  const r = (rules ?? []).find((q) => q.column === column && ruleMatches(q, v));
  return r ? { tone: r.tone, icon: TONE_ICON[r.tone], rule: r } : null;
}
/** Заливка шкалой: доля 0…1 от наименьшего к наибольшему значению колонки. */
export function shadeShare(v: Cell | undefined, lo: number, hi: number): number | null {
  const d = toDecimal(v);
  if (d == null || !Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  return hi === lo ? 0.5 : Math.min(1, Math.max(0, (Number(d) - lo) / (hi - lo)));
}

// --- пометки под графиком -------------------------------------------------------

export interface NoteKey { key: "axis_not_zero" | "axis_clipped" | "axis_rejected" | "labels_thinned" | "more_hidden" | "other_why" | "units_split" | "units_hidden" | "partial_rows"; n?: number; why?: string }
/** Пометки, которые настройка не может спрятать. Тексты подставляет окно. */
export function lookNotes(a: { axis: AxisPlan; thinned: boolean; hidden: number; otherWhy?: Arranged["otherWhy"]; partial?: boolean }): NoteKey[] {
  const out: NoteKey[] = [];
  if (a.axis.rejected.length) out.push({ key: "axis_rejected" });
  if (a.axis.notZero) out.push({ key: "axis_not_zero" });
  if (a.axis.clipped) out.push({ key: "axis_clipped" });
  if (a.thinned) out.push({ key: "labels_thinned" });
  if (a.hidden > 0) out.push({ key: "more_hidden", n: a.hidden });
  if (a.otherWhy === "not_additive" || a.otherWhy === "units") out.push({ key: "other_why", why: a.otherWhy });
  if (a.partial) out.push({ key: "partial_rows" });
  return out;
}

// --- вспомогательное для показа дат -------------------------------------------------
export const dateLabel = (c: Cell | undefined, col: ResultColumn | undefined, lang: Lang): string =>
  col && (col.type === "date" || col.type === "datetime") && typeof c === "string" ? formatDateValue(c, col.type, col.dateStep, lang) : String(c ?? "");

/** Пустой ли вид: ничего не задано. Такой график выглядит как раньше. */
export function isPlainLook(look: Look | undefined): boolean {
  if (!look) return true;
  return Object.values(look).every((v) => v == null || v === "" || v === false || (typeof v === "object" && Object.keys(v as object).length === 0));
}

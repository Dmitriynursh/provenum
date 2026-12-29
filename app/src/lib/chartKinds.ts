// Единая сборка графика с видом (Chart.look) и новыми видами: combo, funnel, waterfall, histogram, map.
// И экран, и выгрузка зовут buildView: одна и та же картина. Старый график без look идёт прежним buildOption без изменений.
import type { Bins, Waterfall, Cell, Chart, ColorKey, NumberFormat, ResultColumn } from "../api/types";
import type { ChartTheme } from "./style";
import { type Colors, buildOption, makeLabeler, mixedUnits, niceAxis, resolveColumns } from "./chartOption";
import { findCountry } from "./countries";
import { formatDecimalString, isNumericType, type Lang } from "./format";
import {
  type Arranged, type GoalInfo, type NoteKey, PALETTE, COLOR_KEYS, arrange, assignColors, formatLook, isPlainLook, labelPlan, labelText, legendPlan, lookNotes, normSort,
  planAxis, sortAvailability, sumDecimals, toDecimal, goalInfo,
} from "./look";

export interface ViewCtx {
  theme: ChartTheme; width: number; height?: number; incompleteFor?: (rows: Cell[][]) => boolean[]; // неполные отрезки считаются по показанным строкам
  bins?: Bins | null; // histogram
  wf?: Waterfall | null; // waterfall: ответ службы
  worldReady?: boolean; // map: контуры зарегистрированы
  otherLabel?: string; // подпись строки «Прочее»
  partial?: "loaded" | "truncated"; // строк больше, чем загружено; результат обрезан пределом источника: по части строк «первые N» и «Прочее» были бы неверны
}

export interface View {
  refuse?: "map_units" | "map_not_additive" | "partial"; // график не нарисован: число на нём было бы неверным
  option: Record<string, unknown> | null; // null — нечего рисовать этим кодом (таблица, число)
  rows: Cell[][]; order: number[]; // показанные строки и их номера в результате
  notes: NoteKey[];
  waterfall?: { sum: string; total: string | null; mismatch: string | null; computed: boolean; missing?: boolean; thinned?: boolean; truncated?: boolean; more?: boolean; note?: string };
  unknownPlaces?: string[]; // map: названия, которых нет в таблице стран
  splitWhy?: "units" | "scale"; // почему графиков два: разные единицы или величины разного масштаба при неизвестной единице
  split?: boolean; // combo с разными единицами: два графика друг под другом
  unitSplit?: { groups: number; hidden: number }; // линия, область, столбцы с разными единицами: по графику на единицу
  binsNote?: { truncated: boolean; nulls: number };
  hidden: number; other: Arranged["other"]; otherWhy?: Arranged["otherWhy"];
  goal: GoalInfo | null;
}

const num = (c: Cell | undefined): number => (c == null || c === "" ? NaN : Number(c));
const hexOf = (k: ColorKey, th: ChartTheme) => PALETTE[th][COLOR_KEYS.indexOf(k)]!;

/** Цвет с прозрачностью: подписи рядом не бледнеют, как при opacity у всей фигуры. */
const withAlpha = (hex: string, a: number): string => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a.toFixed(2)})`; };

const NEW_TYPES = new Set(["combo", "funnel", "waterfall", "histogram", "map"]);
/** Нужен ли новый путь: вид задан, вид из новых, либо порядок, предел или «Прочее» (их без этого пути не применить). */
export const needsLook = (chart: Chart): boolean => !isPlainLook(chart.look) || NEW_TYPES.has(chart.type) || !!chart.limit || !!chart.other || (!!chart.sort && chart.sort !== "query");

/** Графику нужны все строки результата: порядок, предел, «Прочее», доли круга и суммы по странам по части строк были бы неверны. */
export function needsAllRows(chart: Chart): boolean {
  if (chart.type === "pie" || chart.type === "map" || chart.type === "funnel") return true;
  return (chart.type === "bar" || chart.type === "stacked") && (!!chart.limit || !!chart.other || normSort(chart.sort) !== "query");
}

/** Просят ли у графика порядок или «Прочее», для которых нужны все строки. */
const ranks = (chart: Chart): boolean => ["bar", "stacked", "pie"].includes(chart.type) && (!!chart.other || normSort(chart.sort) !== "query");

/** Круг из многих долей не читается: без своих настроек остаются самые большие, остальные складываются в «Прочее (n)».
 *  Доли круга и так считаются от суммы всех строк, поэтому итог не меняется. Отрицательные, разные единицы и часть строк — не складываем. */
export const PIE_MAX = 8;
export function pieFolds(chart: Chart, columns: ResultColumn[], rows: Cell[][], partial?: ViewCtx["partial"]): boolean {
  if (chart.type !== "pie" || chart.limit || chart.other || partial || rows.length <= PIE_MAX || normSort(chart.sort) !== "query") return false;
  const r = resolveColumns(chart, columns);
  return r.y.length === 1 && r.series < 0 && !mixedUnits(chart, columns) && rows.every((row) => row[r.y[0]!] == null || Number(row[r.y[0]!]) >= 0);
}

/** Строки после сортировки, предела и «Прочее». order — номера строк результата, по ним открывается паспорт. */
export function arrangeRows(chart: Chart, columns: ResultColumn[], rows: Cell[][], ctx?: Pick<ViewCtx, "otherLabel" | "partial">): { rows: Cell[][]; order: number[]; arranged: Arranged | null } {
  const r = resolveColumns(chart, columns);
  const yi = r.y[0];
  const listy = chart.type === "bar" || chart.type === "stacked" || chart.type === "pie";
  if (!listy || yi == null || r.series >= 0 || r.y.length !== 1) {
    const lim = chart.limit && chart.limit > 0 ? chart.limit : undefined;
    const shown = lim ? rows.slice(0, lim) : rows;
    return { rows: shown, order: shown.map((_, i) => i), arranged: lim && rows.length > lim ? { rows: shown, order: shown.map((_, i) => i), hidden: rows.length - lim, other: null } : null };
  }
  const av = sortAvailability(chart, columns, r.x);
  const fold = pieFolds(chart, columns, rows, ctx?.partial);
  const sort = normSort(chart.sort);
  const part = !!ctx?.partial && ranks(chart); // порядок и остаток по части строк не считаем: оставляем порядок запроса
  const arranged = fold ? arrange(rows, { x: r.x, y: yi, sort: "value_desc", limit: PIE_MAX - 1, other: true, additive: true }) : arrange(rows, {
    x: r.x, y: yi, sort: !part && (av.value || (sort === "label" && av.label)) ? sort : "query", limit: chart.limit, other: part ? undefined : chart.other,
    additive: !!columns[yi]?.additive, mixedUnits: mixedUnits(chart, columns), sortable: av.value || av.label,
  });
  const out = arranged.rows.slice(), order = arranged.order.slice();
  if (arranged.other) {
    const o: Cell[] = columns.map(() => null);
    o[r.x] = (ctx?.otherLabel ?? "Прочее") + (fold ? ` (${arranged.other.count})` : "");
    o[yi] = arranged.other.value;
    out.push(o); order.push(-1); // -1: строки в результате нет, паспорт не открывается
  }
  return { rows: out, order, arranged };
}

// --- пометки "не помещается" ----------------------------------------------------------

function baseColors(col: Colors, ctx: ViewCtx) { return { ...col, cat: PALETTE[ctx.theme] }; }

const axisStyle = (col: Colors) => ({ axisLine: { lineStyle: { color: col.line } }, axisLabel: { color: col.mut }, splitLine: { lineStyle: { color: col.line } } });

function tooltipBase(col: Colors, trigger: "axis" | "item" = "axis") {
  return { trigger, confine: true, backgroundColor: col.ink, borderWidth: 0, textStyle: { color: col.card, fontSize: 13 } };
}

/** Применить look к готовому описанию линейного/столбцового графика из buildOption. */
function applyLook(option: Record<string, unknown>, chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, ctx: ViewCtx, notes: { thinned: boolean }, axisOut: { plan: ReturnType<typeof planAxis> }): void {
  const look = chart.look ?? {};
  const r = resolveColumns(chart, columns);
  const series = (option.series as Record<string, unknown>[]) ?? [];
  const yUnit = columns[r.y[0] ?? 0]?.unit ?? null;
  const fmt = look.format;
  const names = [...new Set(series.map((s) => String(s.name ?? "")))];
  const single = names.length <= 1;
  const th = ctx.theme;
  if (chart.type === "pie") {
    const s0 = series[0] as { data: { name: string; value: number; full: string; itemStyle: Record<string, unknown> }[] };
    const m = assignColors(s0.data.map((d) => d.name), look.colors);
    s0.data.forEach((d, i) => { d.itemStyle = { ...d.itemStyle, color: hexOf(m[d.name]!, th) }; d.full = formatLook(rows[i]?.[r.y[0] ?? 1], yUnit, { ...fmt, scale: "none", decimals: undefined }, lang).full; });
    const lp = legendPlan(look, 2, ctx.width);
    option.legend = lp === "none" ? undefined : lp === "right" ? { type: "scroll", orient: "vertical", right: 4, top: "middle", textStyle: { color: col.mut } } : { bottom: 0, textStyle: { color: col.mut } };
    if (look.labels === "none") (s0 as Record<string, unknown>).label = { show: false };
    return;
  }
  // цвета рядов по значению ряда
  const colorOf = (name: string): string => {
    const explicit = look.colors?.[name];
    if (explicit) return hexOf(explicit, th);
    if (single) return hexOf("c1", th);
    return hexOf(assignColors(names, look.colors, r.series < 0 ? names[0] : undefined)[name]!, th);
  };
  const horiz = !!look.horizontal && (chart.type === "bar" || chart.type === "stacked");
    // подписи значений
  const lbl = labelPlan(look.labels, rows.length, horiz ? (ctx.height ?? 300) * 1.6 : ctx.width, 46);
  notes.thinned = look.labels === "all" && lbl.thinned;
  series.forEach((s) => {
    const c = colorOf(String(s.name ?? ""));
    s.color = c;
    if (s.type === "line" && s.itemStyle === undefined) s.itemStyle = { color: c };
    const nm = String(s.name ?? "");
    const si = Math.max(0, names.indexOf(nm));
    const yi = r.series >= 0 ? (r.y[0] ?? 1) : (r.y[si] ?? r.y[0] ?? 1);
    if (look.labels && look.labels !== "none" && s.data) {
      const data = s.data as unknown[];
      const catCount = data.length;
      const plan = catCount === lbl.show.length ? lbl.show : labelPlan(look.labels, catCount, ctx.width, 46).show;
      s.data = data.map((v, i) => {
        if (!plan[i] || v == null) return v;
        const item = (typeof v === "object" ? v : { value: v }) as Record<string, unknown>;
        const raw = r.series >= 0 ? undefined : rows[i]?.[yi];
        const text = raw !== undefined ? labelText(raw, yUnit, fmt, lang) : labelText(String((item.value as number)), yUnit, fmt, lang);
        return { ...item, label: { show: true, position: s.type === "bar" ? (chart.type === "stacked" ? "inside" : horiz ? "right" : "top") : "top", color: col.ink, fontSize: 12, formatter: text } };
      });
    }
  });
  // легенда
  const lp = legendPlan(look, names.length, ctx.width);
  option.legend = lp === "none" ? undefined : lp === "right"
    ? { data: names, type: "scroll", orient: "vertical", right: 0, top: 8, textStyle: { color: col.mut, width: 110, overflow: "truncate" } }
    : { data: names, bottom: 0, textStyle: { color: col.mut } };
  // значения для оси: данные рядов, при накоплении суммы, и цель
  const goal = goalInfo(look, undefined);
  const vals: number[] = [];
  if (chart.type === "stacked") {
    const n = Math.max(0, ...series.map((s) => (s.data as unknown[]).length));
    for (let i = 0; i < n; i++) {
      vals.push(series.reduce((a, s) => { const v = num(valOf((s.data as unknown[])[i]) as Cell); return a + (v > 0 ? v : 0); }, 0));
      vals.push(series.reduce((a, s) => { const v = num(valOf((s.data as unknown[])[i]) as Cell); return a + (v < 0 ? v : 0); }, 0));
    }
  } else series.forEach((s) => (s.data as unknown[]).forEach((v) => vals.push(num(valOf(v) as Cell))));
  const axis = planAxis(chart.type, look, vals);
  axisOut.plan = axis;
  const withGoal = goal ? [...vals, Number(goal.value)] : vals;
  const fin = withGoal.filter((v) => Number.isFinite(v));
  const nice = fin.length ? niceAxis(Math.min(...fin), Math.max(...fin)) : null;
  const maxAbs = nice ? Math.max(Math.abs(nice.min), Math.abs(nice.max)) : 0;
  void maxAbs;
  const valueAxis: Record<string, unknown> = {
    type: "value", ...(nice ? { min: axis.min ?? nice.min, max: axis.max ?? nice.max, ...(axis.min == null && axis.max == null ? { interval: nice.interval } : {}) } : {}),
    ...axisStyle(col),
    axisLabel: { color: col.mut, formatter: (v: number) => (v === 0 ? "0" : labelText(String(+Number(v).toPrecision(12)), yUnit, fmt?.decimals != null || fmt?.scale ? fmt : { ...fmt, scale: "auto" }, lang)) },
  };
  if (look.yTitle) { valueAxis.name = look.yTitle; valueAxis.nameTextStyle = { color: col.mut, align: horiz ? "center" : "left" }; if (horiz) { valueAxis.nameLocation = "middle"; valueAxis.nameGap = 28; } }
  const catAxis = option.xAxis as Record<string, unknown>;
  if (look.xTitle) { catAxis.name = look.xTitle; catAxis.nameLocation = horiz ? "end" : "middle"; catAxis.nameGap = horiz ? 8 : 26; catAxis.nameTextStyle = { color: col.mut }; }
  if (horiz) {
    option.xAxis = valueAxis;
    option.yAxis = { ...catAxis, inverse: true, splitLine: { show: false } };
  } else option.yAxis = valueAxis;
  const g = option.grid as Record<string, number>;
  if (look.xTitle && !horiz) g.bottom = (g.bottom ?? 28) + 18;
  if (lp === "right") g.right = 130;
  if (lp === "bottom" && !look.xTitle) g.bottom = Math.max(g.bottom ?? 28, 36);
  if (lp === "bottom" && look.xTitle) g.bottom = (g.bottom ?? 28) + 14;
  if (lp === "none" && !look.xTitle) g.bottom = 28;
  // цель: линия и подпись
  const gi = goalInfo(look, undefined);
  if (gi && series[0]) {
    const label = gi.label ? `${gi.label}: ${formatLook(gi.value, yUnit, fmt, lang).short}` : formatLook(gi.value, yUnit, fmt, lang).short;
    (series[0] as Record<string, unknown>).markLine = { silent: true, symbol: "none", animation: false, lineStyle: { color: col.ink, type: "dashed", width: 1.5 }, label: { formatter: label, color: col.ink, position: "insideEndTop", fontSize: 12 }, data: [horiz ? { xAxis: Number(gi.value) } : { yAxis: Number(gi.value) }] };
  }
  // подсказка: полные числа
  const full = (v: Cell | undefined) => formatLook(v, yUnit, { ...fmt, scale: "none", decimals: undefined }, lang);
  const un = formatLook("0", yUnit, fmt, lang).unit;
  if (r.series < 0 && series.length) {
    const prev = (option.tooltip as Record<string, unknown>) ?? {};
    const cats = (catAxis.data as string[]) ?? [];
    const colOfSeries = (si: number) => r.y[si] ?? r.y[0] ?? 1;
    option.tooltip = {
      ...prev,
      formatter: (ps: { dataIndex: number; seriesIndex: number; marker: string; seriesName: string }[] | { dataIndex: number; seriesIndex: number; marker: string; seriesName: string }) => {
        const list = Array.isArray(ps) ? ps : [ps];
        const seen = new Set<string>();
        const uniq = list.filter((p) => { if (seen.has(p.seriesName)) return false; seen.add(p.seriesName); return true; });
        const i = list[0]!.dataIndex;
        return `${cats[i] ?? ""}<br/>` + uniq.map((p) => { const si = Math.max(0, names.indexOf(p.seriesName)); return `${p.marker}${p.seriesName}: ${full(rows[i]?.[colOfSeries(si)]).full}${un ? " " + un : ""}`; }).join("<br/>");
      },
    };
  }
}
const valOf = (v: unknown): unknown => (v && typeof v === "object" && "value" in (v as object) ? (v as { value: unknown }).value : v);

// --- вспомогательные описания ----------------------------------------------------------

function emptyAxisOnlyCat(col: Colors, cats: string[], horiz = false) {
  return { type: "category", data: cats, axisLine: { lineStyle: { color: col.line } }, axisLabel: { color: col.mut, hideOverlap: true, ...(horiz ? { width: 110, overflow: "truncate" } : {}) }, splitLine: { show: false }, axisTick: { show: false }, ...(horiz ? { inverse: true } : {}) };
}

function valueAxisFrom(values: number[], extra: number[], col: Colors, unit: string | null, fmt: NumberFormat | undefined, lang: Lang, plan: ReturnType<typeof planAxis>, target = 5) {
  const fin = [...values, ...extra].filter((v) => Number.isFinite(v));
  const nice = fin.length ? niceAxis(Math.min(...fin), Math.max(...fin), target) : null;
  return {
    type: "value", ...(nice ? { min: plan.min ?? nice.min, max: plan.max ?? nice.max, ...(plan.min == null && plan.max == null ? { interval: nice.interval } : {}) } : {}), ...axisStyle(col),
    axisLabel: { color: col.mut, formatter: (v: number) => (v === 0 ? "0" : labelText(String(+Number(v).toPrecision(12)), unit, fmt?.decimals != null || fmt?.scale ? fmt : { ...fmt, scale: "auto" }, lang)) },
  };
}

let ruler: CanvasRenderingContext2D | null | undefined;
const textW = (s: string): number => {
  if (ruler === undefined) ruler = typeof document === "undefined" || /jsdom/i.test(navigator.userAgent) ? null : document.createElement("canvas").getContext("2d");
  if (!ruler) return s.length * 7;
  ruler.font = `12px ${FONT}`;
  return ruler.measureText(s).width;
};
/** Графики друг под другом с общей осью категорий: подписи осей значений разной ширины сдвигали бы столбец и точку одного месяца. Общий отступ слева равняет края; рамку по подписям (containLabel) для них не включаем. */
export function alignLeft(axes: Record<string, unknown>[], width = textW): number {
  const w = axes.map((a) => {
    const lo = Number(a.min), hi = Number(a.max), step = Number(a.interval);
    const f = (a.axisLabel as { formatter?: unknown } | undefined)?.formatter;
    const say = (v: number) => (typeof f === "function" ? String((f as (v: number) => string)(v)) : String(v));
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return 0;
    const ticks = step > 0 && (hi - lo) / step <= 50 ? Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + i * step) : [lo, hi];
    return Math.max(...ticks.map((v) => width(say(v))));
  });
  return 16 + Math.ceil(Math.max(0, ...w)); // 8 до края и 8 между подписью и осью
}

const FLAT = { right: 28, containLabel: false, outerBoundsMode: "none" };
const gridBox = { left: 8, right: 16, top: 24, bottom: 28, containLabel: true };
const FONT = "Onest Variable, Onest, Segoe UI, sans-serif";

// --- combo ---------------------------------------------------------------------------

function comboOption(chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, ctx: ViewCtx, notes: NoteKey[], axisOut: { plan: ReturnType<typeof planAxis> }) {
  const look = chart.look ?? {};
  const r = resolveColumns(chart, columns);
  const idx = (n: string) => columns.findIndex((c) => c.name === n);
  const barCols = chart.y.map(idx).filter((i) => i >= 0), lineCols = (chart.lines ?? []).map(idx).filter((i) => i >= 0);
  const xi = r.x;
  const xl = makeLabeler(columns, rows, xi, lang);
  const cats = rows.map((row) => xl(row[xi]));
  const units = new Set([...barCols, ...lineCols].map((i) => columns[i]!.unit ?? ""));
  // единица неизвестна, а величины различаются в десять раз и больше: на общей оси меньшая лежала бы на нуле, рисуем два графика
  const top0 = (idxs: number[]) => Math.max(0, ...idxs.flatMap((i) => rows.map((row) => Math.abs(num(row[i])))).filter(Number.isFinite));
  const hiBar = top0(barCols), hiLine = top0(lineCols);
  const apart = units.has("") && hiBar > 0 && hiLine > 0 && Math.max(hiBar, hiLine) >= 10 * Math.min(hiBar, hiLine);
  const split = barCols.length > 0 && lineCols.length > 0 && (units.size > 1 || apart);
  const all = [...barCols.map((i) => ({ i, type: "bar" as const })), ...lineCols.map((i) => ({ i, type: "line" as const }))];
  const names = all.map((s) => columns[s.i]!.name);
  const cmap = assignColors(names, look.colors, names[0]);
  const colorOf = (n: string) => hexOf(look.colors?.[n] ?? cmap[n]!, ctx.theme);
  const mk = (s: { i: number; type: "bar" | "line" }, gi: number) => {
    const nm = columns[s.i]!.name;
    const unit = columns[s.i]!.unit;
    const lbl = labelPlan(look.labels, rows.length, ctx.width, 46).show;
    return {
      name: nm, type: s.type, xAxisIndex: gi, yAxisIndex: gi, color: colorOf(nm), symbol: "circle", symbolSize: 6,
      ...(s.type === "bar" ? { itemStyle: { borderRadius: [3, 3, 0, 0] } } : { lineStyle: { width: 2 } }),
      data: rows.map((row, k) => { const v = num(row[s.i]); const pale = inc[k] && s.type === "bar" ? { itemStyle: { opacity: 0.35, borderRadius: [3, 3, 0, 0] } } : inc[k] ? { itemStyle: { color: col.card, borderColor: colorOf(nm), borderWidth: 2 }, symbolSize: 8 } : null; return !(lbl[k] && Number.isFinite(v)) ? (pale ? { value: v, ...pale } : v) : { ...pale, value: v, label: { show: true, position: "top", color: col.ink, fontSize: 12, formatter: labelText(row[s.i], unit, look.format, lang) } }; }),
    };
  };
  const inc = ctx.incompleteFor?.(rows) ?? [];
  const fullTip = (ps: { dataIndex: number; seriesName: string; marker: string }[] | { dataIndex: number; seriesName: string; marker: string }) => {
    const list = Array.isArray(ps) ? ps : [ps];
    const i = list[0]!.dataIndex;
    return `${cats[i] ?? ""}<br/>` + list.map((p) => { const ci = columns.findIndex((c) => c.name === p.seriesName); const f = formatLook(rows[i]?.[ci], columns[ci]?.unit, { ...look.format, scale: "none", decimals: undefined }, lang); return `${p.marker}${p.seriesName}: ${f.full}${f.unit ? " " + f.unit : ""}`; }).join("<br/>");
  };
  const lp = legendPlan(look, names.length, ctx.width);
  const base = { color: PALETTE[ctx.theme], textStyle: { color: col.mut, fontFamily: FONT }, animation: false, aria: { enabled: true, label: { enabled: false } }, tooltip: { ...tooltipBase(col), formatter: fullTip },
    legend: lp === "none" ? undefined : { bottom: 0, data: names, textStyle: { color: col.mut }, formatter: (n: string) => { const u = columns.find((c) => c.name === n)?.unit; return u && units.size > 1 ? `${n}, ${u}` : n; } } };
  const plan = (idxs: number[]) => planAxis(chart.type, look, idxs.flatMap((i) => rows.map((row) => num(row[i]))));
  if (!split) {
    const p = plan([...barCols, ...lineCols]);
    axisOut.plan = p;
    const u = columns[all[0]?.i ?? 0]?.unit ?? null;
    const goal = goalInfo(look, undefined);
    const series = all.map((s, k) => { const o = mk(s, 0) as Record<string, unknown>; if (k === 0 && goal) o.markLine = { silent: true, symbol: "none", lineStyle: { color: col.ink, type: "dashed" }, label: { formatter: goal.label || goal.value, color: col.ink }, data: [{ yAxis: Number(goal.value) }] }; return o; });
    return { ...base, grid: { ...gridBox, bottom: lp === "bottom" ? 40 : 28 }, xAxis: { ...emptyAxisOnlyCat(col, cats), name: look.xTitle }, yAxis: { ...valueAxisFrom(rows.flatMap((row) => [...barCols, ...lineCols].map((i) => num(row[i]))), goal ? [Number(goal.value)] : [], col, u, look.format, lang, p), name: look.yTitle }, series };
  }
  // разные единицы: два графика друг под другом с общей осью категорий, ось значений у каждого своя, но по одной у графика
  const pb = plan(barCols), pl = plan(lineCols);
  axisOut.plan = { min: pb.min ?? pl.min, max: pb.max ?? pl.max, notZero: pb.notZero || pl.notZero, clipped: pb.clipped || pl.clipped, rejected: [...pb.rejected, ...pl.rejected] };
  const ub = columns[barCols[0]!]!.unit, ul = columns[lineCols[0]!]!.unit;
  const top = 12, gap = 20, names2 = 22, foot = lp === "bottom" ? 30 : 6; // names2 — подписи общей оси под нижним графиком
  const h = ctx.height ?? 320, usable = Math.max(80, h - top - gap - names2 - foot);
  const h1 = Math.round(usable * 0.5), h2 = usable - h1;
  const yAxis = [{ ...valueAxisFrom(rows.flatMap((row) => barCols.map((i) => num(row[i]))), [], col, ub, look.format, lang, pb, 2), gridIndex: 0 },
    { ...valueAxisFrom(rows.flatMap((row) => lineCols.map((i) => num(row[i]))), [], col, ul, look.format, lang, pl, 2), gridIndex: 1 }];
  const left = alignLeft(yAxis);
  return {
    ...base,
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [{ ...FLAT, left, top, height: h1 }, { ...FLAT, left, top: top + h1 + gap, height: h2 }],
    xAxis: [{ ...emptyAxisOnlyCat(col, cats), gridIndex: 0, axisLabel: { show: false } }, { ...emptyAxisOnlyCat(col, cats), gridIndex: 1 }],
    yAxis,
    series: all.map((s) => mk(s, s.type === "bar" ? 0 : 1)),
    _split: units.size > 1 ? "units" : "scale",
  } as Record<string, unknown>;
  void notes;
}

// --- funnel ---------------------------------------------------------------------------

function funnelOption(chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, ctx: ViewCtx) {
  const look = chart.look ?? {};
  const r = resolveColumns(chart, columns);
  const yi = r.y[0] ?? 1;
  const unit = columns[yi]?.unit ?? null;
  const first = num(rows[0]?.[yi]);
  const names = rows.map((row) => String(row[r.x] ?? ""));
  const pct = (a: number, b: number) => (b > 0 && Number.isFinite(a) ? formatDecimalString(String(Math.round((a / b) * 1000) / 10), lang) + (lang === "ru" ? "\u00a0%" : "%") : "—");
  const ofFirst = lang === "ru" ? "от первого" : "of first", ofPrev = lang === "ru" ? "от предыдущего" : "of previous";
  const color = hexOf(look.colors?.[names[0] ?? ""] ?? "c1", ctx.theme);
  const data = rows.map((row, i) => {
    const v = num(row[yi]);
    const f = formatLook(row[yi], unit, look.format, lang);
    const prev = i === 0 ? NaN : num(rows[i - 1]![yi]);
    const c = hexOf(look.colors?.[names[i]!] ?? "c1", ctx.theme) || color;
    return { name: names[i]!, value: v, shown: f.short, full: formatLook(row[yi], unit, { ...look.format, scale: "none", decimals: undefined }, lang).full, p1: pct(v, first), p0: i === 0 ? "" : pct(v, prev), itemStyle: { color: withAlpha(c, rows.length > 1 ? 1 - (i / (rows.length - 1)) * 0.5 : 1), borderRadius: [0, 3, 3, 0] } };
  });
  const maxV = Math.max(1, ...data.map((d) => (Number.isFinite(d.value) ? d.value : 0)));
  const label = (d: (typeof data)[number]) => `{v|${d.shown}}\n{m|${d.p1} ${ofFirst}${d.p0 ? ` · ${d.p0} ${ofPrev}` : ""}}`;
  return {
    color: PALETTE[ctx.theme], textStyle: { color: col.mut, fontFamily: FONT }, animation: false, aria: { enabled: true, label: { enabled: false } },
    grid: { left: 8, right: 8, top: 8, bottom: 8, containLabel: true },
    tooltip: { ...tooltipBase(col, "item"), formatter: (p: { data: (typeof data)[number] }) => `${p.data.name}: ${p.data.full}${unit ? " " + unit : ""}<br/>${ofFirst}: ${p.data.p1}${p.data.p0 ? `<br/>${ofPrev}: ${p.data.p0}` : ""}` },
    xAxis: { type: "value", min: 0, max: maxV * 2.3, show: false },
    yAxis: { type: "category", data: names, inverse: true, axisTick: { show: false }, axisLine: { show: false }, axisLabel: { color: col.ink, fontSize: 12, width: 96, overflow: "truncate" } },
    series: [{ type: "bar", barWidth: "58%", data: data.map((d) => ({ ...d, label: { show: true, position: "right", color: col.ink, fontSize: 11, lineHeight: 15, formatter: label(d), rich: { v: { fontWeight: 600, fontSize: 13, color: col.ink }, m: { fontSize: 11, color: col.mut } } } })) }],
  } as Record<string, unknown>;
}

// --- waterfall --------------------------------------------------------------------------

/** Водопад: слагаемые, итог и сверку считает служба (result.waterfall); окно только рисует. */
function waterfallOption(chart: Chart, columns: ResultColumn[], wf: Waterfall, col: Colors, lang: Lang, ctx: ViewCtx) {
  const look = chart.look ?? {};
  const r = resolveColumns(chart, columns);
  const yi = r.y[0] ?? 1;
  const unit = columns[yi]?.unit ?? null;
  const xl = makeLabeler(columns, [], r.x, lang);
  const vals = wf.steps.map((s) => toDecimal(s.value) ?? "0");
  const sum = wf.check ? toDecimal(wf.check.sum) ?? sumDecimals(vals) : sumDecimals(vals);
  const total: string | null = toDecimal(wf.total);
  const computed = wf.totalFrom === "computed";
  const mismatch = wf.check && !wf.check.ok ? toDecimal(wf.check.diff) ?? "?" : null;
  const missing = false;
  const parts = wf.steps;
  const cats = [...wf.steps.map((s) => xl(s.label)), ...(total != null ? [chart.total || (lang === "ru" ? "Итого" : "Total")] : [])];
  // столбец стоит между прежним и новым итогом. Ниже нуля он откладывается вниз от нуля (ось складывает плюс и минус раздельно),
  // а при переходе через ноль состоит из двух частей: над нулём и под ним
  const add = (v: number): number => +v.toPrecision(15); // 0,1 + 0,2 без хвоста двоичной дроби
  let run = 0;
  const base: number[] = [], up: (number | null)[] = [], down: (number | null)[] = [], tot: (number | null)[] = [];
  const upN: (number | null)[] = [], downN: (number | null)[] = [], ext: number[] = [0];
  parts.forEach((_q, k) => {
    const v = Number(vals[k]), a = run, b = add(run + v), lo = Math.min(a, b), hi = Math.max(a, b);
    const cross = lo < 0 && hi > 0;
    const main = cross ? hi : hi <= 0 && lo < 0 ? add(lo - hi) : add(hi - lo), rest = cross ? lo : null;
    base.push(cross ? 0 : hi <= 0 ? hi : lo);
    up.push(v >= 0 ? main : null); down.push(v < 0 ? main : null); upN.push(v >= 0 ? rest : null); downN.push(v < 0 ? rest : null);
    tot.push(null);
    ext.push(lo, hi);
    run = b;
  });
  if (total != null) { base.push(0); up.push(null); down.push(null); upN.push(null); downN.push(null); tot.push(Number(total)); ext.push(Number(total)); }
  const fmtV = (v: string | null) => formatLook(v, unit, look.format?.scale || look.format?.decimals != null ? look.format : { ...look.format, scale: "auto", ...(ctx.width < 420 ? { decimals: 0 } : {}) }, lang); // подписи на столбцах короткие, полное число в подсказке
  const goodC = hexOf("c1", ctx.theme), badC = hexOf("c2", ctx.theme), totC = col.mut;
  const lbl = (text: string, below: boolean) => ({ show: true, position: below ? "bottom" : "top", color: col.ink, fontSize: 12, formatter: text });
  const lp = labelPlan(look.labels === "none" ? "none" : "all", cats.length, Math.max(120, ctx.width - 64), 66); // подписи столбцов не налезают друг на друга: что не помещается, остаётся в подсказке
  const thinned = look.labels !== "none" && lp.thinned;
  const round = (v: number) => ({ value: v, itemStyle: { borderRadius: v < 0 ? [0, 0, 3, 3] : [3, 3, 0, 0] } });
  const withLabels = (arr: (number | null)[], pick: (k: number) => string) => arr.map((v, k) => (v == null ? null : !lp.show[k] ? round(v) : { ...round(v), label: lbl(pick(k), v < 0) }));
  const signed = (k: number) => { const v = vals[k]!; const f = fmtV(v.replace("-", "")); return (v.startsWith("-") ? "▼" : "▲") + f.short; }; // значок и число: знак виден и без цвета
  const axis = planAxis("waterfall", look, ext);
  return {
    color: PALETTE[ctx.theme], textStyle: { color: col.mut, fontFamily: FONT }, animation: false, aria: { enabled: true, label: { enabled: false } },
    grid: { ...gridBox, top: 34, bottom: look.xTitle ? 46 : 28 },
    tooltip: { ...tooltipBase(col), formatter: (ps: { dataIndex: number }[]) => { const i = ps[0]!.dataIndex; const isTot = total != null && i === cats.length - 1; const f = isTot ? fmtV(total) : formatLook(vals[i], unit, { ...look.format, scale: "none", decimals: undefined }, lang); return `${cats[i]}<br/>${isTot ? f.full : (vals[i]!.startsWith("-") ? "−" : "+") + formatLook(vals[i]!.replace("-", ""), unit, { ...look.format, scale: "none", decimals: undefined }, lang).full}${f.unit ? " " + f.unit : ""}`; } },
    xAxis: { ...emptyAxisOnlyCat(col, cats), name: look.xTitle, nameLocation: "middle", nameGap: 26 },
    yAxis: { ...valueAxisFrom(ext, [], col, unit, look.format, lang, axis), name: look.yTitle, nameTextStyle: { color: col.mut, align: "left" } },
    series: [
      { type: "bar", stack: "w", silent: true, itemStyle: { color: "transparent" }, emphasis: { disabled: true }, data: base },
      { name: lang === "ru" ? "Рост" : "Increase", type: "bar", stack: "w", color: goodC, itemStyle: { color: goodC, borderRadius: [3, 3, 0, 0] }, data: withLabels(up, (k) => signed(k)) },
      { name: lang === "ru" ? "Снижение" : "Decrease", type: "bar", stack: "w", color: badC, itemStyle: { color: badC, borderRadius: [3, 3, 0, 0] }, data: withLabels(down, (k) => signed(k)) },
      { name: lang === "ru" ? "Итого" : "Total", type: "bar", stack: "w", color: totC, itemStyle: { color: totC, borderRadius: [3, 3, 0, 0] }, data: withLabels(tot, () => fmtV(total).short),
        ...(look.goal && toDecimal(look.goal.value) ? { markLine: { silent: true, symbol: "none", lineStyle: { color: col.ink, type: "dashed" }, label: { formatter: look.goal.label || look.goal.value, color: col.ink }, data: [{ yAxis: Number(look.goal.value) }] } } : {}) },
      ...(upN.some((v) => v != null) ? [{ name: lang === "ru" ? "Рост" : "Increase", type: "bar", stack: "w", color: goodC, itemStyle: { color: goodC }, data: upN }] : []),
      ...(downN.some((v) => v != null) ? [{ name: lang === "ru" ? "Снижение" : "Decrease", type: "bar", stack: "w", color: badC, itemStyle: { color: badC }, data: downN }] : []),
    ],
    _wf: { sum, total, mismatch, computed, missing, thinned, truncated: wf.truncated, more: wf.more, note: wf.note },
  } as Record<string, unknown>;
}

// --- histogram --------------------------------------------------------------------------

/** Границы отрезков с таким числом знаков, чтобы соседние различались (службе приходят и длинные дроби). */
export function roundEdges(edges: string[]): string[] {
  const nums = edges.map(Number);
  for (let d = 0; d <= 6; d++) {
    const r = nums.map((v) => Number(v.toFixed(d)));
    if (r.every((v, i) => i === 0 || v > r[i - 1]!)) return r.map((v) => String(v));
  }
  return nums.map((v) => String(+v.toFixed(6)));
}

function histogramOption(chart: Chart, columns: ResultColumn[], col: Colors, lang: Lang, ctx: ViewCtx) {
  const look = chart.look ?? {};
  const b = ctx.bins;
  if (!b) return null;
  const r = resolveColumns(chart, columns);
  const unit = columns[r.y[0] ?? r.x]?.unit ?? null;
  const edges = roundEdges(b.edges);
  const fmt = { ...look.format, scale: look.format?.scale ?? ("auto" as const) };
  const short = (v: string) => formatLook(v, unit, fmt, lang).short;
  const cats = b.counts.map((_, i) => `${short(edges[i]!)}–${short(edges[i + 1]!)}`);
  const axis = planAxis("histogram", look, b.counts);
  const color = hexOf(look.colors?.[columns[r.y[0] ?? r.x]?.name ?? ""] ?? "c1", ctx.theme);
  const lbl = labelPlan(look.labels, b.counts.length, ctx.width, 40).show;
  const small = (ctx.height ?? 300) < 260; // в маленькой плитке подписи не вращаем и название оси не пишем: график важнее
  const slant = !small && cats.length > Math.max(3, Math.floor(ctx.width / 110));
  return {
    color: PALETTE[ctx.theme], textStyle: { color: col.mut, fontFamily: FONT }, animation: false, aria: { enabled: true, label: { enabled: false } },
    grid: { left: 12, right: 16, top: small ? 22 : 30, bottom: small ? 26 : 58 + (slant ? 22 : 0), containLabel: true },
    tooltip: { ...tooltipBase(col), formatter: (ps: { dataIndex: number }[]) => { const i = ps[0]!.dataIndex; const f = (v: string) => formatLook(v, unit, { ...look.format, scale: "none", decimals: undefined }, lang).full; return `${f(edges[i]!)} – ${f(edges[i + 1]!)}${i === b.counts.length - 1 ? " (" + (lang === "ru" ? "включая правую границу" : "right edge included") + ")" : ""}<br/>${lang === "ru" ? "Строк" : "Rows"}: ${formatDecimalString(String(b.counts[i]), lang)}`; } },
    xAxis: { ...emptyAxisOnlyCat(col, cats), axisLabel: { color: col.mut, hideOverlap: true, ...(slant ? { rotate: 30 } : {}) }, ...(small && !look.xTitle ? {} : { name: look.xTitle ?? columns[r.y[0] ?? r.x]?.name, nameLocation: "middle", nameGap: slant ? 62 : 38, nameTextStyle: { color: col.mut } }) },
    yAxis: { ...valueAxisFrom(b.counts, [], col, null, undefined, lang, axis), name: look.yTitle ?? (lang === "ru" ? "строк" : "rows"), nameTextStyle: { color: col.mut, align: "left" } },
    series: [{ type: "bar", barCategoryGap: "6%", color, itemStyle: { color, borderRadius: [3, 3, 0, 0] }, data: b.counts.map((v, i) => (lbl[i] ? { value: v, label: { show: true, position: "top", color: col.ink, fontSize: 12, formatter: formatDecimalString(String(v), lang) } } : v)) }],
  } as Record<string, unknown>;
}

/** Размер карты по меньшей стороне плитки с её пропорциями (контуры примерно 1,95 : 1): растянуть по ширине нельзя. */
const mapSize = (ctx: ViewCtx): number => Math.round(Math.min(ctx.width, (ctx.height ?? ctx.width / 2) * 1.95));

/** Колонки валюты или единицы: по знаниям, а если знаний нет — текстовые с говорящим названием (как в сводной у службы). */
const unitColumns = (columns: ResultColumn[]): number[] => {
  const known = columns.some((c) => c.unitKey !== undefined);
  return columns.flatMap((c, i) => ((known ? c.unitKey === true : !isNumericType(c.type) && /currency|валют|^curr$|^units?$|unit_?of_?meas|measure_?unit|^uom$|^единиц|^ед_?изм/i.test(c.name)) ? [i] : []));
};

// --- map --------------------------------------------------------------------------------

function mapOption(chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, ctx: ViewCtx, unknown: string[]): Record<string, unknown> | { refuse: NonNullable<View["refuse"]> } {
  const look = chart.look ?? {};
  const idx = (n?: string) => (n ? columns.findIndex((c) => c.name === n) : -1);
  const pi = idx(chart.place), lat = idx(chart.lat), lon = idx(chart.lon);
  const r = resolveColumns(chart, columns);
  const asked = r.y[0] ?? -1; // сохранённый раньше график мог взять величиной саму широту: такой размер кружка ничего не значит
  const yi = asked >= 0 && asked !== lat && asked !== lon ? asked : columns.findIndex((c, i) => isNumericType(c.type) && i !== pi && i !== lat && i !== lon);
  const unit = yi >= 0 ? columns[yi]?.unit ?? null : null;
  if (yi >= 0 && unitColumns(columns).some((k) => k !== yi && new Set(rows.map((row) => String(row[k] ?? ""))).size > 1)) return { refuse: "map_units" }; // тенге и доллары на одной шкале ничего не значат
  if (pi >= 0 && yi >= 0 && !columns[yi]!.additive) {
    const seen = new Set<string>();
    for (const row of rows) { const a = findCountry(row[pi])?.atlas; if (!a || row[yi] == null) continue; if (seen.has(a)) return { refuse: "map_not_additive" }; seen.add(a); } // средние двух строк одной страны не складываем
  }
  const accent = hexOf("c1", ctx.theme);
  const land = ctx.theme === "polosa" ? "#ece7e2" : ctx.theme === "night" ? "#35312d" : "#e6e8f1";
  const common = { color: PALETTE[ctx.theme], textStyle: { color: col.mut, fontFamily: FONT }, animation: false, aria: { enabled: true, label: { enabled: false } } };
  if (pi >= 0) {
    const sums = new Map<string, { atlas: string; ru: string; v: string[] }>();
    rows.forEach((row) => {
      const c = findCountry(row[pi]);
      if (!c || c.atlas === "Antarctica") { const s = String(row[pi] ?? "").trim() || "—"; if (!unknown.includes(s)) unknown.push(s); return; } // Антарктиды на карте нет: перечисляем, а не молчим
      const e = sums.get(c.atlas) ?? { atlas: c.atlas, ru: c.ru, v: [] };
      const d = yi >= 0 ? toDecimal(row[yi]) : "1";
      if (d != null) e.v.push(d);
      sums.set(c.atlas, e);
    });
    const data = [...sums.values()].map((e) => { const total = sumDecimals(e.v); return { name: e.atlas, value: Number(total), label: lang === "ru" ? e.ru : e.atlas, full: formatLook(total, unit, { ...look.format, scale: "none", decimals: undefined }, lang), shown: formatLook(total, unit, look.format, lang).short }; });
    const vals = data.map((d) => d.value);
    const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
    return { ...common,
      tooltip: { ...tooltipBase(col, "item"), formatter: (p: { data?: (typeof data)[number]; name: string }) => (p.data ? `${p.data.label}: ${p.data.full.full}${p.data.full.unit ? " " + p.data.full.unit : ""}` : p.name) },
      visualMap: { min: lo, max: hi || 1, show: false, inRange: { color: [ctx.theme === "polosa" ? "#f6d9d0" : ctx.theme === "night" ? "#33365a" : "#dfe5fb", accent] }, calculable: false },
      series: [{ type: "map", map: "world", roam: false, layoutCenter: ["50%", "50%"], layoutSize: mapSize(ctx), aspectScale: 0.75, // пропорции контуров не зависят от размера плитки: лишнее место остаётся по бокам
     itemStyle: { areaColor: land, borderColor: col.card, borderWidth: 0.5 }, emphasis: { itemStyle: { areaColor: accent }, label: { show: false } }, select: { disabled: true }, data }],
    } as Record<string, unknown>;
  }
  const pts = rows.map((row, i) => ({ i, lat: num(row[lat]), lon: num(row[lon]), v: yi >= 0 ? row[yi] : null })).filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon) && Math.abs(p.lat) <= 90 && Math.abs(p.lon) <= 180);
  pts.length < rows.length && unknown.push(...rows.map((row, i) => ({ i, row })).filter((q) => !pts.some((p) => p.i === q.i)).map((q) => `#${q.i + 1}`));
  const mx = Math.max(1, ...pts.map((p) => Math.abs(num(p.v)) || 0));
  return { ...common,
    tooltip: { ...tooltipBase(col, "item"), formatter: (p: { data: { full: string; i: number } }) => p.data.full },
    geo: { map: "world", roam: false, layoutCenter: ["50%", "50%"], layoutSize: mapSize(ctx), aspectScale: 0.75, // пропорции контуров не зависят от размера плитки: лишнее место остаётся по бокам
     itemStyle: { areaColor: land, borderColor: col.card, borderWidth: 0.5 }, emphasis: { disabled: true }, select: { disabled: true } },
    series: [{ type: "scatter", coordinateSystem: "geo", symbolSize: (v: number[]) => 8 + 18 * Math.sqrt(Math.abs(v[2] ?? 0) / mx), itemStyle: { color: accent, opacity: 0.8, borderColor: col.card, borderWidth: 1 },
      data: pts.map((p) => ({ value: [p.lon, p.lat, num(p.v) || 0], i: p.i, full: `${rows[p.i]!.filter((_, k) => k !== lat && k !== lon && k !== yi).join(", ")}${yi >= 0 ? (rows[p.i]!.length > 3 ? ": " : `${columns[yi]!.name}: `) + formatLook(p.v, unit, { ...look.format, scale: "none", decimals: undefined }, lang).full : ""}` })) }],
  } as Record<string, unknown>;
}

// --- щелчок по графику ----

const labelsX = (chart: Chart, columns: ResultColumn[], rows: Cell[][], lang: Lang): string[] => { const l = makeLabeler(columns, rows, resolveColumns(chart, columns).x, lang); return rows.map((row) => l(row[resolveColumns(chart, columns).x])); };

/** Место значения x на оси графика: при разбивке на ряды у оси категории, а не строки. −1 — такого значения на графике нет. */
export function categoryOf(chart: Chart, columns: ResultColumn[], rows: Cell[][], value: Cell, lang: Lang): number {
  const r = resolveColumns(chart, columns);
  if (r.series < 0 || chart.type === "pie") return rows.findIndex((row) => row[r.x] === value);
  if (unitSplit(chart, columns, rows)) return [...new Set(rows.map((row) => row[r.x]))].indexOf(value);
  return [...new Set(labelsX(chart, columns, rows, lang))].indexOf(makeLabeler(columns, rows, r.x, lang)(value));
}

/** По какой строке и какой колонке щёлкнули. null — это не число результата (линия прошлого периода, пустое место, вид без щелчка). */
export function pointAt(chart: Chart, columns: ResultColumn[], rows: Cell[][], q: { dataIndex?: number; seriesName?: string }, lang: Lang): { row: number; column: number } | null {
  const i = q.dataIndex;
  if (i == null || ["map", "funnel", "histogram", "waterfall"].includes(chart.type)) return null;
  const r = resolveColumns(chart, columns);
  const y0 = r.y[0] ?? 0;
  if (chart.type === "pie" || chart.type === "scatter") return rows[i] ? { row: i, column: y0 } : null;
  if (r.series >= 0 && chart.type !== "combo") {
    const sp = unitSplit(chart, columns, rows);
    let row = -1;
    if (sp) {
      const x = [...new Set(rows.map((k) => k[r.x]))][i];
      row = x === undefined ? -1 : rows.findIndex((k) => k[r.x] === x && String(k[r.series] ?? "") === q.seriesName);
    } else {
      const xs = labelsX(chart, columns, rows, lang), sl = makeLabeler(columns, rows, r.series, lang), cat = [...new Set(xs)][i];
      row = cat === undefined ? -1 : rows.findIndex((k, n) => xs[n] === cat && sl(k[r.series]) === q.seriesName);
    }
    return row >= 0 ? { row, column: y0 } : null;
  }
  const drawn = chart.type === "combo" ? [...chart.y, ...(chart.lines ?? [])].map((n) => columns.findIndex((c) => c.name === n)).filter((k) => k >= 0) : r.y;
  const column = drawn.find((k) => columns[k]!.name === q.seriesName);
  return column === undefined || !rows[i] ? null : { row: i, column };
}

// --- вход ---------------------------------------------------------------------------------

/** Подпись «ещё идёт» у незаконченного периода: один раз, над самым высоким значением. У точки, где уже подписано число, ничего не меняем. */
export function markRunning(view: View, cats: Set<string>, text: string, mut: string, width: number): void {
  const o = view.option as { xAxis?: { type?: string; data?: unknown[] } | unknown[]; series?: { type: string; data?: unknown[]; stack?: string }[] } | null;
  if (!cats.size || width < 260 || !o?.xAxis || Array.isArray(o.xAxis) || o.xAxis.type !== "category" || !o.xAxis.data || !o.series) return;
  const at = o.xAxis.data.findIndex((c) => cats.has(String(c)));
  const val = (d: unknown): number => Number(d != null && typeof d === "object" ? (d as { value?: unknown }).value ?? NaN : d ?? NaN);
  const here = o.series.map((s, i) => ({ i, d: s.data?.[at], v: val(s.data?.[at]) })).filter((q) => Number.isFinite(q.v));
  if (at < 0 || !here.length || here.some((q) => (q.d as { label?: unknown })?.label)) return;
  const top = o.series.some((s) => s.stack) ? here[here.length - 1]! : here.reduce((a, b) => (b.v > a.v ? b : a));
  const s = o.series[top.i]!, right = at > o.xAxis.data.length / 2;
  const item = { ...(typeof top.d === "object" ? (top.d as object) : { value: top.d }), label: { show: true, position: "top", ...(s.type === "line" ? { align: right ? "right" : "left" } : {}), color: mut, fontSize: 11, formatter: text } };
  o.series = o.series.map((q, i) => (i === top.i ? { ...q, data: q.data!.map((d, k) => (k === at ? item : d)) } : q));
}

/** Единая сборка: описание графика, показанные строки, обязательные пометки. null в option — этот код ничего не рисует (число, таблица). */
export function buildView(chart: Chart, columns: ResultColumn[], rows: Cell[][], col0: Colors, lang: Lang, ctx: ViewCtx): View {
  const col = baseColors(col0, ctx);
  const a = arrangeRows(chart, columns, rows, ctx);
  const goal = goalInfo(chart.look, undefined);
  const view: View = { option: null, rows: a.rows, order: a.order, notes: [], hidden: a.arranged?.hidden ?? 0, other: a.arranged?.other ?? null, otherWhy: a.arranged?.otherWhy, goal };
  const th = { thinned: false };
  const axisOut = { plan: planAxis(chart.type, chart.look, []) };
  const finish = (): View => { view.notes = lookNotes({ axis: axisOut.plan, thinned: th.thinned, hidden: view.hidden, otherWhy: view.otherWhy, partial: !!ctx.partial && (ranks(chart) || chart.type === "pie" || chart.type === "map") }); return view; };
  if (ctx.partial === "loaded" && (chart.type === "pie" || chart.type === "map")) { view.refuse = "partial"; view.hidden = 0; return view; } // доли и суммы по части строк неверны
  switch (chart.type) {
    case "combo": {
      const o = comboOption(chart, columns, a.rows, col, lang, ctx, view.notes, axisOut);
      view.splitWhy = (o as Record<string, unknown>)._split as View["splitWhy"]; view.split = !!view.splitWhy; view.option = o; return finish();
    }
    case "funnel": view.option = funnelOption(chart, columns, a.rows, col, lang, ctx); return finish();
    case "waterfall": {
      if (!ctx.wf) return finish();
      const o = waterfallOption(chart, columns, ctx.wf, col, lang, ctx);
      view.waterfall = (o as { _wf: View["waterfall"] })._wf; view.option = o;
      axisOut.plan = planAxis("waterfall", chart.look, []);
      th.thinned = !!view.waterfall?.thinned;
      return finish();
    }
    case "histogram": view.option = histogramOption(chart, columns, col, lang, ctx); if (ctx.bins) view.binsNote = { truncated: ctx.bins.truncated, nulls: ctx.bins.nulls }; return finish();
    case "map": { const unknown: string[] = []; const o = mapOption(chart, columns, a.rows, col, lang, ctx, unknown); if ("refuse" in o) view.refuse = o.refuse as View["refuse"]; else view.option = o; view.unknownPlaces = unknown; return finish(); }
    default: {
      if (chart.type === "table" || chart.type === "number" || chart.type === "heat" || chart.type === "pivot") return view;
      const sp = unitSplit(chart, columns, rows);
      if (sp) return splitByUnit(chart, columns, rows, col, lang, ctx, sp, view);
      const o = buildOption(chart, columns, a.rows, col, lang, ctx.width < 440, ctx.incompleteFor?.(a.rows)) as Record<string, unknown>;
      if (!isPlainLook(chart.look)) applyLook(o, chart, columns, a.rows, col, lang, ctx, th, axisOut);
      view.option = o;
      return finish();
    }
  }
}

// --- разные единицы в рядах одного графика: по маленькому графику на единицу, ось общая ---------------------------

export const MAX_UNIT_GROUPS = 4;
export interface UnitSplit { kind: "y" | "series"; groups: { label: string; unit: string | null; y: string[]; value?: string }[]; hidden: number }

/** Нужно ли делить график по единицам: ряды-колонки с разными единицами либо ряды-значения в колонке валюты или единицы. null — не нужно. */
export function unitSplit(chart: Chart, columns: ResultColumn[], rows: Cell[][]): UnitSplit | null {
  if (!["line", "area", "bar", "stacked"].includes(chart.type)) return null;
  const r = resolveColumns(chart, columns);
  const sc = r.series >= 0 ? columns[r.series] : undefined;
  const keyCol = columns.some((c) => c.unitKey !== undefined) ? sc?.unitKey === true : !!sc && /currency|валют|unit|единиц|curr\b/i.test(sc.name);
  if (keyCol && r.y.length > 0) {
    const values = [...new Set(rows.map((row) => String(row[r.series] ?? "")))];
    if (values.length < 2) return null;
    const groups = values.slice(0, MAX_UNIT_GROUPS).map((v) => ({ label: v, unit: v, y: [columns[r.y[0]!]!.name], value: v }));
    return { kind: "series", groups, hidden: Math.max(0, values.length - MAX_UNIT_GROUPS) };
  }
  if (r.series >= 0 || r.y.length < 2) return null;
  // колонка без известной единицы не создаёт своей группы: она идёт с первой
  const known = [...new Set(r.y.map((i) => columns[i]!.unit?.trim() || "").filter(Boolean))];
  if (known.length < 2) return null;
  const by = new Map<string, string[]>();
  for (const i of r.y) { const u = columns[i]!.unit?.trim() || known[0]!; (by.get(u) ?? by.set(u, []).get(u)!).push(columns[i]!.name); }
  const all = [...by.entries()];
  return { kind: "y", groups: all.slice(0, MAX_UNIT_GROUPS).map(([u, y]) => ({ label: u || y.join(", "), unit: u || null, y })), hidden: Math.max(0, all.length - MAX_UNIT_GROUPS) };
}

function splitByUnit(chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, ctx: ViewCtx, sp: UnitSplit, view: View): View {
  const r = resolveColumns(chart, columns);
  const n = sp.groups.length;
  const H = ctx.height ?? 300, gap = 36, bottom = 40, top = 14;
  const gh = Math.max(48, Math.floor((H - top - bottom - (n - 1) * gap) / n));
  const unionX = [...new Set(rows.map((row) => row[r.x]))];
  const noteKeys = new Map<string, import("./look").NoteKey>();
  let thinned = false;
  // цвет у каждого ряда свой на всём графике: первый ряд c1, остальные по очереди; назначенное человеком не трогаем
  const allNames = sp.kind === "series" ? sp.groups.map((g) => g.label) : sp.groups.flatMap((g) => g.y);
  const cmap = assignColors(allNames, chart.look?.colors, sp.kind === "y" ? allNames[0] : undefined);
  const subs = sp.groups.map((g, gi) => {
    const colors = { ...(chart.look?.colors ?? {}), ...Object.fromEntries((sp.kind === "series" ? [[g.y[0]!, chart.look?.colors?.[g.label] ?? COLOR_KEYS[gi]!]] : g.y.map((y) => [y, cmap[y]!]))) };
    const gChart: Chart = { ...chart, y: g.y, sort: undefined, limit: undefined, other: undefined, look: { ...chart.look, colors }, ...(sp.kind === "series" ? { series: undefined } : {}) };
    const gRows = sp.kind === "series"
      ? unionX.map((x) => rows.find((row) => row[r.x] === x && String(row[r.series] ?? "") === g.value) ?? columns.map((_, i) => (i === r.x ? x : null)))
      : rows;
    const th = { thinned: false };
    const axisOut = { plan: planAxis(chart.type, chart.look, []) };
    const o = buildOption(gChart, columns, gRows, baseColors(col, ctx), lang, ctx.width < 440, ctx.incompleteFor?.(gRows)) as Record<string, unknown>;
    applyLook(o, gChart, columns, gRows, baseColors(col, ctx), lang, ctx, th, axisOut);
    for (const k of lookNotes({ axis: axisOut.plan, thinned: th.thinned, hidden: 0 })) noteKeys.set(k.key, k);
    thinned = thinned || th.thinned;
    return { o, g, gRows };
  });
  const series: Record<string, unknown>[] = [], xAxis: Record<string, unknown>[] = [], yAxis: Record<string, unknown>[] = [], grid: Record<string, unknown>[] = [];
  const offsets: number[] = [];
  const names: string[] = [];
  subs.forEach(({ o, g }, i) => {
    offsets.push(series.length);
    const sx = o.xAxis as Record<string, unknown>, sy = o.yAxis as Record<string, unknown>;
    xAxis.push({ ...sx, gridIndex: i, axisLabel: { ...(sx.axisLabel as object), show: i === n - 1 }, axisTick: { show: i === n - 1 } });
    const ny = typeof sy.min === "number" && typeof sy.max === "number" && !chart.look?.yMin && !chart.look?.yMax ? niceAxis(sy.min, sy.max, 2) : null; // ровный шаг: 0, 250, 500, а не 0, 300, 500
    yAxis.push({ ...sy, ...(ny ? { min: ny.min, max: ny.max, interval: ny.interval } : {}), gridIndex: i, name: g.label, nameLocation: "end", nameTextStyle: { color: col.mut, align: "left" } });
    grid.push({ left: 8, right: 16, top: top + i * (gh + gap) + 12, height: gh - 12, containLabel: true });
    for (const s of o.series as Record<string, unknown>[]) {
      const ns = { ...s, xAxisIndex: i, yAxisIndex: i } as Record<string, unknown>;
      if (sp.kind === "series" && ns.name === g.y[0]) ns.name = g.label;
      series.push(ns);
      if (!names.includes(String(ns.name))) names.push(String(ns.name));
    }
  });
  const left = alignLeft(yAxis);
  grid.forEach((g, i) => { Object.assign(g, FLAT, { left }); if (i === n - 1) g.height = Math.max(28, Number(g.height) - 22); }); // 22 — подписи общей оси
  const fmts = subs.map((s) => (s.o.tooltip as { formatter?: (p: unknown) => string } | undefined)?.formatter);
  const bounds = offsets.map((o, i) => [o, i + 1 < offsets.length ? offsets[i + 1]! : series.length] as const);
  const option: Record<string, unknown> = {
    ...(subs[0]!.o), grid, xAxis, yAxis, series, axisPointer: { link: [{ xAxisIndex: "all" }] },
    legend: sp.kind === "series" || legendPlan(chart.look, names.length, ctx.width) === "none" ? undefined : { bottom: 0, data: names, textStyle: { color: col.mut } },
    tooltip: {
      ...(subs[0]!.o.tooltip as object),
      formatter: (ps: { seriesIndex: number; dataIndex: number }[] | { seriesIndex: number; dataIndex: number }) => {
        const list = Array.isArray(ps) ? ps : [ps];
        const out: string[] = [];
        bounds.forEach(([a, b], gi) => {
          const part = list.filter((p) => p.seriesIndex >= a && p.seriesIndex < b).map((p) => ({ ...p, seriesIndex: p.seriesIndex - a }));
          if (!part.length) return;
          const f = fmts[gi];
          const rowsG = subs[gi]!.gRows;
          out.push(f ? f(part) : part.map((p) => `${(p as unknown as { marker: string; seriesName: string }).marker}${(p as unknown as { seriesName: string }).seriesName}: ${String(rowsG[p.dataIndex]?.[r.y[0] ?? 0] ?? "")}`).join("<br/>"));
        });
        return out.join("<hr style='border:0;border-top:1px solid #8884;margin:4px 0'/>");
      },
    },
  };
  view.option = option;
  view.rows = rows; view.order = rows.map((_, i) => i);
  view.unitSplit = { groups: n, hidden: sp.hidden };
  const keys = [...noteKeys.values()];
  if (thinned) keys.push({ key: "labels_thinned" });
  if (sp.hidden > 0) keys.push({ key: "units_hidden", n: sp.hidden });
  keys.push({ key: "units_split" });
  view.notes = keys;
  return view;
}

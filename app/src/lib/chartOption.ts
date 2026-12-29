// Описание графика для ECharts из ограниченного описания Chart. Кода от модели здесь нет.
import type { Cell, Chart, ColumnType, ResultColumn } from "../api/types";
import { formatDateValue, formatDecimalString, isNumericType, type Lang } from "./format";
import { stepByDates } from "./incomplete";

const rgbOf = (c: string): [number, number, number] => {
  const h = /^#([0-9a-f]{6})$/i.exec(c);
  if (h) return [0, 2, 4].map((i) => parseInt(h[1]!.slice(i, i + 2), 16)) as [number, number, number];
  const m = /(\d+(?:\.\d+)?)[ ,]+(\d+(?:\.\d+)?)[ ,]+(\d+(?:\.\d+)?)/.exec(c);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [74, 93, 240];
};
/** n оттенков одного синего: от насыщенного к светлому (в порядке яркости), без цветов состояний. */
export function blueShades(base: string, card: string, n: number): string[] {
  const a = rgbOf(base), b = rgbOf(card);
  return Array.from({ length: n }, (_, i) => { const k = n <= 1 ? 0 : (i / (n - 1)) * 0.72; return `#${a.map((v, j) => Math.round(v * (1 - k) + b[j]! * k).toString(16).padStart(2, "0")).join("")}`; });
}

export interface Colors { ink: string; mut: string; line: string; pos: string; neg: string; card: string; palette: string[] }

export interface Resolved { x: number; y: number[]; series: number }

/** Подобрать колонки: то, что названо в описании, иначе первая текстовая и первые числовые. */
export function resolveColumns(chart: Chart, columns: ResultColumn[]): Resolved {
  const idx = (n?: string) => (n ? columns.findIndex((c) => c.name === n) : -1);
  let x = idx(chart.x ?? chart.key);
  if (x < 0) x = columns.findIndex((c) => !isNumericType(c.type as ColumnType));
  if (x < 0) x = 0;
  let y = chart.y.map(idx).filter((i) => i >= 0 && isNumericType(columns[i]!.type)); // «32 дн.», «не число» и т. п. в график не берём
  if (y.length === 0) y = columns.map((c, i) => (isNumericType(c.type) && i !== x ? i : -1)).filter((i) => i >= 0).slice(0, 1);
  return { x, y, series: idx(chart.series) };
}

/** «Красивый» шаг оси: 1, 2, 2,5, 5 × 10^k, около пяти делений. */
export function niceAxis(min: number, max: number, target = 5): { min: number; max: number; interval: number } {
  const lo = Math.min(min, 0), hi = Math.max(max, 0);
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / target, p = 10 ** Math.floor(Math.log10(raw));
  const interval = [1, 2, 2.5, 5, 10].map((m) => m * p).find((x) => x >= raw - 1e-12)!;
  const r = (v: number) => +v.toPrecision(12);
  return { min: r(Math.floor(lo / interval + 1e-9) * interval), max: r(Math.ceil(hi / interval - 1e-9) * interval), interval: r(interval) };
}

const SUFFIX: Record<Lang, string[]> = { ru: ["", " тыс.", " млн", " млрд"], en: ["", "K", "M", "B"] };

/**
 * Подписи оси: знаков после запятой ровно столько, сколько нужно шагу оси, поэтому подписи не повторяются
 * (шаг 0,5 даёт «0,0; 0,5; 1,0», а не «0; 1; 1»). Большие числа сокращаются по порядку величины.
 */
export function tickFormatter(interval: number, maxAbs: number, lang: Lang): (v: number) => string {
  const tier = maxAbs >= 1e9 ? 3 : maxAbs >= 1e6 ? 2 : maxAbs >= 1e4 ? 1 : 0;
  const scale = 10 ** (tier * 3), step = interval / scale;
  let d = 0;
  while (d < 8 && Math.abs(+step.toFixed(d) - step) > step * 1e-9) d++;
  // ноль без суффикса: «0», а не «0 тыс.»
  return (v: number) => (v === 0 ? "0" : formatDecimalString((v / scale).toFixed(d), lang) + SUFFIX[lang][tier]);
}

/** Ряды с разными единицами нельзя сравнивать по длине: разбивка по колонке валюты или единицы. */
export function mixedUnits(chart: Chart, columns: ResultColumn[]): boolean {
  if (chart.type === "table" || chart.type === "number") return false;
  const r = resolveColumns(chart, columns);
  const cs = [columns[r.x], r.series >= 0 ? columns[r.series] : undefined];
  // есть поле unitKey (ядро знает колонки валюты и единицы) — пользуемся только им; нет — угадываем по имени
  if (columns.some((c) => c.unitKey !== undefined)) return cs.some((c) => c?.unitKey === true);
  return cs.some((c) => !!c && /currency|валют|unit|единиц|curr\b/i.test(c.name));
}

const num = (c: Cell | undefined): number => (c == null || c === "" ? NaN : Number(c));

/** Подпись значения колонки: даты по языку; шаг («янв 2025») только если ядро доказало его полем dateStep, иначе полная дата. */
export function makeLabeler(columns: ResultColumn[], rows: Cell[][], ci: number, lang: Lang): (v: Cell | undefined) => string {
  const col = columns[ci];
  if (!col || (col.type !== "date" && col.type !== "datetime")) return (v) => String(v ?? "");
  // Шаг не доказан, но каждая дата — первое число и месяцы идут подряд: «янв 2025» говорит то же, что «01.01.2025», и короче.
  // Квартал и год по самим датам не называем: это могли быть и снимки на первое число.
  const step = col.dateStep ?? (stepByDates(rows.map((r) => r[ci] as string | null)) === "month" ? "month" : undefined);
  return (v) => (typeof v === "string" ? formatDateValue(v, col.type, step, lang) : String(v ?? ""));
}

/** Столбики строками (одна мера, без разбивки): единственный вид, который рисуется списком. */
export function isBars(chart: Chart, columns: ResultColumn[]): boolean {
  const r = resolveColumns(chart, columns);
  return chart.type === "bar" && r.y.length === 1 && r.series < 0;
}

/** Сколько строк показать. Высота плитки ограничивает только столбики: линия, область и круг берут все точки, иначе конец периода пропал бы. */
export function rowCap(chart: Chart, columns: ResultColumn[], maxRows?: number): number {
  return Math.max(1, Math.min(chart.limit ?? Infinity, isBars(chart, columns) ? maxRows ?? Infinity : Infinity));
}

export function buildOption(chart: Chart, columns: ResultColumn[], rows: Cell[][], col: Colors, lang: Lang, small = false, incompleteRows?: boolean[]): Record<string, unknown> {
  const r = resolveColumns(chart, columns);
  const labeler = (ci: number) => makeLabeler(columns, rows, ci, lang);
  const xl = labeler(r.x), sl = r.series >= 0 ? labeler(r.series) : (v: Cell | undefined) => String(v ?? "");
  const cats = rows.map((row) => xl(row[r.x]));
  const fmt = (v: Cell | undefined) => (v == null ? "" : formatDecimalString(String(v), lang));
  const base = {
    color: col.palette, textStyle: { color: col.mut, fontFamily: "Onest Variable, Onest, Segoe UI, sans-serif" }, animation: false,
    tooltip: { trigger: chart.type === "pie" || chart.type === "scatter" ? "item" : "axis", confine: true, backgroundColor: col.ink, borderWidth: 0, textStyle: { color: col.card, fontSize: 13 } },
    aria: { enabled: true, label: { enabled: false } },
  };
  if (chart.type === "pie") {
    const yi = r.y[0] ?? 1;
    return { ...base, legend: small ? { type: "scroll", orient: "vertical", right: 4, top: "middle", textStyle: { color: col.mut, width: 120, overflow: "truncate" }, pageIconSize: 10, formatter: (name: string) => { const tot = rows.reduce((a, row) => a + num(row[yi]), 0) || 1; const row = rows.find((q) => xl(q[r.x]) === name); return row ? `${name} ${Math.round((num(row[yi]) / tot) * 100)}%` : name; } } : { bottom: 0, textStyle: { color: col.mut } }, series: [{ type: "pie", radius: small ? ["40%", "72%"] : ["38%", "68%"], center: [small ? "32%" : "50%", small ? "50%" : "44%"], label: small ? { show: false } : { color: col.ink, width: 140, overflow: "truncate", formatter: "{b}: {d}%" }, labelLine: small ? { show: false } : undefined,
      itemStyle: { borderColor: col.card, borderWidth: 2 },
      data: rows.map((row, i) => ({ name: xl(row[r.x]), value: num(row[yi]), full: fmt(row[yi]), itemStyle: { color: blueShades(col.pos, col.card, rows.length)[i] } })) }],
      tooltip: { ...base.tooltip, formatter: (p: { name: string; data: { full: string }; percent: number }) => `${p.name}: ${p.data.full} (${p.percent}%)` } };
  }
  // числа осей по языку окна, как в тексте (тысячные группы, десятичный знак)
  const axisNum = (v: number) => formatDecimalString(String(+Number(v).toPrecision(12)), lang);
  const valueAxisFor = (values: number[]) => {
    const fin = values.filter((v) => Number.isFinite(v));
    if (fin.length === 0) return { axisLine: { lineStyle: { color: col.line } }, axisLabel: { color: col.mut, formatter: axisNum }, splitLine: { lineStyle: { color: col.line } } };
    const nice = niceAxis(Math.min(...fin), Math.max(...fin));
    const maxAbs = Math.max(Math.abs(nice.min), Math.abs(nice.max));
    return { ...nice, axisLine: { lineStyle: { color: col.line } }, axisLabel: { color: col.mut, formatter: tickFormatter(nice.interval, maxAbs, lang) }, splitLine: { lineStyle: { color: col.line } } };
  };
  const axisCommon = { axisLine: { lineStyle: { color: col.line } }, axisLabel: { color: col.mut }, splitLine: { lineStyle: { color: col.line } } };
  const grid = { left: 8, right: 16, top: 24, bottom: 28, containLabel: true };
  let owner: number[] = [];
  const tipFmt = (names: string[]) => (ps: { dataIndex: number; seriesIndex: number; marker: string; seriesName: string }[] | { dataIndex: number; seriesIndex: number; marker: string; seriesName: string }) => {
    const seen = new Set<number>();
    const list = (Array.isArray(ps) ? ps : [ps]).filter((p) => { const k = owner[p.seriesIndex] ?? p.seriesIndex; if (seen.has(k)) return false; seen.add(k); return true; }); // пунктирный ряд неполной точки не дублирует основной
    const i = list[0]!.dataIndex;
    return `${cats[i] ?? ""}<br/>` + list.map((p) => { const k = owner[p.seriesIndex] ?? p.seriesIndex; return `${p.marker}${names[k] ?? p.seriesName}: ${fmt(rows[i]?.[r.y[k] ?? 0])}`; }).join("<br/>");
  };
  if (chart.type === "scatter") {
    const [xi, yi] = [r.y[0] ?? r.x, r.y[1] ?? r.y[0] ?? 1];
    return { ...base, grid, xAxis: { type: "value", ...valueAxisFor(rows.map((row) => num(row[xi]))), name: columns[xi]?.name }, yAxis: { type: "value", ...valueAxisFor(rows.map((row) => num(row[yi]))), name: columns[yi]?.name },
      tooltip: { ...base.tooltip, formatter: (p: { dataIndex: number }) => `${fmt(rows[p.dataIndex]?.[xi])}; ${fmt(rows[p.dataIndex]?.[yi])}` },
      series: [{ type: "scatter", symbolSize: 9, data: rows.map((row) => [num(row[xi]), num(row[yi])]) }] };
  }
  // линия, область, столбцы с накоплением: оси по категориям
  let seriesDefs: { name: string; data: number[]; yi: number }[];
  let catList = cats;
  if (r.series >= 0 && r.y.length > 0) {
    const names = [...new Set(rows.map((row) => sl(row[r.series])))];
    catList = [...new Set(cats)];
    seriesDefs = names.map((n) => ({ name: n, yi: r.y[0]!, data: catList.map((c) => { const hit = rows.find((row) => sl(row[r.series]) === n && xl(row[r.x]) === c); return num(hit?.[r.y[0]!]); }) }));
  } else {
    seriesDefs = r.y.map((yi) => ({ name: columns[yi]!.name, yi, data: rows.map((row) => num(row[yi])) }));
  }
  const incCats = new Set(rows.filter((_, i) => incompleteRows?.[i]).map((row) => xl(row[r.x])));
  const incIdx = catList.map((c) => incCats.has(c));
  const anyInc = incIdx.some(Boolean);
  const kind = chart.type === "stacked" || chart.type === "bar" ? "bar" : "line";
  const stackedOrPlain = chart.type === "stacked"
    ? catList.flatMap((_, i) => [seriesDefs.reduce((a, sd) => a + (sd.data[i]! > 0 ? sd.data[i]! : 0), 0), seriesDefs.reduce((a, sd) => a + (sd.data[i]! < 0 ? sd.data[i]! : 0), 0)])
    : seriesDefs.flatMap((sd) => sd.data);
  // линия и область соединяют точки только по оси времени или по упорядоченным числам; категории показываем точками без соединения
  const xt = columns[r.x]?.type;
  const ordered = xt === "date" || xt === "datetime" || isNumericType(xt as ColumnType);
  owner = seriesDefs.flatMap((_, si) => (anyInc && kind === "line" && ordered ? [si, si] : [si])); // какой исходный ряд у каждого нарисованного
  return {
    ...base, grid: { ...grid, bottom: seriesDefs.length > 1 ? 36 : 28 }, legend: seriesDefs.length > 1 ? { type: "scroll", bottom: 0, pageIconColor: col.mut, pageIconInactiveColor: col.line, pageTextStyle: { color: col.mut }, textStyle: { color: col.mut } } : undefined,
    xAxis: { type: "category", data: catList, ...axisCommon, splitLine: { show: false } }, yAxis: { type: "value", ...valueAxisFor(stackedOrPlain) },
    tooltip: { ...base.tooltip, formatter: r.series >= 0 ? undefined : tipFmt(seriesDefs.map((s) => s.name)) },
    series: seriesDefs.flatMap((s, si) => {
      const mk = (data: unknown[], extra: Record<string, unknown> = {}) => ({
        name: s.name, type: kind, data, smooth: false, symbol: "circle", symbolSize: 6,
        ...(chart.type === "stacked" ? { stack: "all" } : {}),
        ...(kind === "bar" ? { itemStyle: { borderRadius: [3, 3, 0, 0] } } : ordered ? { lineStyle: { width: 2 } } : { lineStyle: { width: 0 }, symbolSize: 9 }),
        ...extra,
      });
      if (!anyInc) return [mk(s.data, chart.type === "area" && ordered ? { areaStyle: { opacity: 0.12 } } : {})];
      // неполные отрезки: столбики бледнее; у линии точка пустая внутри, отрезок к ней пунктиром
      if (kind === "bar") return [mk(s.data.map((v, i) => (incIdx[i] ? { value: v, itemStyle: { opacity: 0.35, borderRadius: [3, 3, 0, 0] } } : v)))];
      if (!ordered) return [mk(s.data)];
      const color = col.palette[si % col.palette.length]!;
      const main = mk(s.data.map((v, i) => (incIdx[i] ? null : v)), { color, ...(chart.type === "area" ? { areaStyle: { opacity: 0.12 } } : {}) });
      const dashed = mk(s.data.map((v, i) => (incIdx[i] ? { value: v, symbol: "circle", symbolSize: 8, itemStyle: { color: col.card, borderColor: color, borderWidth: 2 } }
        : (incIdx[i - 1] || incIdx[i + 1]) ? { value: v, symbol: "none" } : null)), { color, lineStyle: { width: 2, type: "dashed" }, z: 3 });
      return [main, dashed];
    }),
  };
}

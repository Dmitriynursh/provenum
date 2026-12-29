// Графики для выгрузки: тот же код описания, что на экране, но через SVG-отрисовку ECharts, светлая тема, ширина под страницу A4.
// Без анимации, скриптов и внешних ссылок. Столбцы-отклонения (один ряд) рисуются тем же устройством, что на экране.
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import type { Bins, Cell, Chart, ResultColumn } from "../api/types";
import { arrangeRows, buildView, needsLook, pieFolds, unitSplit, type View } from "./chartKinds";
import { useKinds } from "./echartsUse";
import { PALETTE, colorHex, formatLook, goalInfo, isPlainLook, ruleFor } from "./look";
import { t } from "../i18n";
import { named } from "./names";
import { incompleteNote, incompleteSegments, type Span } from "./incomplete";
import type { StyleId } from "./style";
import { type Colors, buildOption, makeLabeler, resolveColumns } from "./chartOption";
import { formatDecimalString, type Lang } from "./format";

useKinds(SVGRenderer);

/** Цвета стилей для файла, значения те же, что в styles.css. */
const FILE_COLORS: Record<StyleId, Colors> = {
  signal: { ink: "#0f1330", mut: "#5d627a", line: "#e4e6ef", pos: "#2b43e6", neg: "#d9553f", card: "#ffffff", palette: PALETTE.signal },
  night: { ink: "#f6f3ee", mut: "#a19b92", line: "#33302c", pos: "#7b8cff", neg: "#ef7a66", card: "#1d1b19", palette: PALETTE.night },
  polosa: { ink: "#16120f", mut: "#6a625c", line: "#e6e1dc", pos: "#d43a1c", neg: "#1f5fd0", card: "#ffffff", palette: PALETTE.polosa },
};
/** Стиль рисунка, который сейчас строится: его задаёт chartSvg. */
let fileStyle: StyleId = "signal";
export let LIGHT: Colors = FILE_COLORS.signal;
/** Столбцы со знаком. В «Полосе» главный цвет красный: рост красным читался бы как потеря, поэтому при знаках цвета меняются местами. */
const signColors = (vals: number[]): { pos: string; neg: string } => (fileStyle === "polosa" && vals.some((v) => v < 0) ? { pos: LIGHT.neg, neg: LIGHT.pos } : { pos: LIGHT.pos, neg: LIGHT.neg });
const useFileStyle = (s: StyleId | undefined) => { fileStyle = s ?? "signal"; LIGHT = FILE_COLORS[fileStyle]; };

export const PAGE_WIDTH = 680; // содержимое страницы A4 при полях 14 мм, 96 точек на дюйм

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** Единица для подписи оси: слово или знак, как в данных. */
function unitOf(columns: ResultColumn[], chart: Chart): string {
  const r = resolveColumns(chart, columns);
  return columns[r.y[0] ?? 0]?.unit ?? "";
}

function barsSvg(chart: Chart, columns: ResultColumn[], rows: Cell[][], lang: Lang, inc: boolean[], note: string): string {
  const r = resolveColumns(chart, columns);
  const yi = r.y[0] ?? 1;
  const unit = columns[yi]?.unit ?? "";
  const xlab = makeLabeler(columns, rows, r.x, lang);
  const vals = rows.map((row) => Number(row[yi])), sc = signColors(vals);
  const mx = Math.max(0, ...vals), mn = Math.min(0, ...vals), sp = mx - mn || 1;
  const L = 170, R = 150, W = PAGE_WIDTH - L - R, RH = 26, top = unit ? 22 : 6;
  const zero = L + (-mn / sp) * W;
  const parts: string[] = [];
  if (unit) parts.push(`<text x="${L}" y="14" font-size="12" fill="${LIGHT.mut}">${esc(unit)}</text>`);
  rows.forEach((row, i) => {
    const y = top + i * RH, v = vals[i]!, w = (Math.abs(v) / sp) * W, neg = v < 0;
    const label = formatDecimalString(String(row[yi] ?? ""), lang);
    parts.push(`<text x="${L - 10}" y="${y + 17}" font-size="13" text-anchor="end" fill="${LIGHT.ink}">${esc(xlab(row[r.x]))}</text>`);
    parts.push(`<rect x="${neg ? zero - w : zero}" y="${y + 4}" width="${w}" height="18" rx="3" fill="${neg ? sc.neg : sc.pos}"${inc[i] ? ' opacity="0.35"' : ""}/>`);
    parts.push(`<text x="${neg ? zero - w - 6 : zero + w + 6}" y="${y + 17}" font-size="13" font-weight="600" text-anchor="${neg ? "end" : "start"}" fill="${LIGHT.ink}">${esc(label)}</text>`);
  });
  parts.push(`<line x1="${zero}" x2="${zero}" y1="${top - 2}" y2="${top + rows.length * RH}" stroke="${LIGHT.mut}" stroke-opacity=".5"/>`);
  if (note) parts.push(`<text x="${L}" y="${top + rows.length * RH + 18}" font-size="12" fill="${LIGHT.mut}">${esc(note)}</text>`);
  const H = top + rows.length * RH + 6 + (note ? 22 : 0);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${PAGE_WIDTH}" height="${H}" viewBox="0 0 ${PAGE_WIDTH} ${H}" font-family="system-ui, Segoe UI, sans-serif" role="img">${parts.join("")}</svg>`;
}

let seq = 0;
/** Убирает то, что нужно только живому окну (стили наведения, классы), и делает имена внутри рисунка своими для каждого графика. */
function forFile(svg: string): string {
  const own = `c${++seq}-`;
  return svg.replace(/<style[\s\S]*?<\/style>/g, "")
    .replace(/<[a-zA-Z][^>]*>/g, (tag) => tag.replace(/\s(?:class|baseProfile|pointer-events|xmlns:xlink|xml:space|ecmeta_[a-z_]+)="[^"]*"/g, "")
      .replace(/(\sid="|url\(#)/g, (m) => m + own));
}

export interface ExportOpts { bins?: Bins | null; wf?: import("../api/types").Waterfall | null; truncated?: boolean; total?: number; style?: StyleId }

/** Показаны не все строки результата: порядок и «Прочее» по части не считаем, а о пропущенных строках пишем в рисунке. */
const partOf = (rows: Cell[][], opts?: ExportOpts): "loaded" | "truncated" | undefined => (opts?.total != null && rows.length < opts.total ? "loaded" : opts?.truncated ? "truncated" : undefined);

/** Длинная пометка переносится по словам: в рисунке текст сам не переносится и обрезался бы краем. */
export function wrap(notes: string[], max: number): string[] {
  return notes.flatMap((n) => {
    const out: string[] = [];
    let cur = "";
    for (const w of n.split(" ")) {
      if (cur && cur.length + 1 + w.length > max) { out.push(cur); cur = w; } else cur = cur ? `${cur} ${w}` : w;
    }
    return cur ? [...out, cur] : out;
  });
}

/** Пометки под графиком: те же слова, что на экране; настройка их не прячет. */
function viewNotes(view: View, lang: Lang, yUnit: string | null | undefined): string[] {
  const out: string[] = [];
  const wf = view.waterfall;
  if (wf?.mismatch != null) out.push(t("ed.wf.mismatch", { sum: formatLook(wf.sum, yUnit, undefined, lang).full, total: formatLook(wf.total, yUnit, undefined, lang).full, diff: formatLook(wf.mismatch, yUnit, undefined, lang).full }));
  if (wf?.truncated || wf?.more) out.push(t("ed.wf.truncated"));
  if (wf?.note) out.push(wf.note);
  if (wf?.computed) out.push(t("ed.wf.computed"));
  if (view.binsNote?.truncated) out.push(t("ed.bins.truncated"));
  if (view.binsNote && view.binsNote.nulls > 0) out.push(t("ed.bins.nulls", { n: view.binsNote.nulls }));
  if (view.unknownPlaces?.length) out.push(t("ed.map.unknown", { list: view.unknownPlaces.slice(0, 12).join(", ") }));
  for (const n of view.notes) out.push(n.key === "axis_not_zero" ? t("ed.note.axisNotZero") : n.key === "axis_clipped" ? t("ed.note.axisClipped") : n.key === "axis_rejected" ? t("ed.note.axisRejected") : n.key === "labels_thinned" ? t("ed.note.labelsThinned") : n.key === "more_hidden" ? t("ed.note.moreHidden", { n: n.n ?? 0 }) : n.key === "units_split" ? t("ed.units.split") : n.key === "units_hidden" ? t("ed.units.hidden", { n: n.n ?? 0 }) : n.key === "partial_rows" ? t("ed.note.partialRows") : t(n.why === "units" ? "ed.note.otherUnits" : "ed.note.otherNotAdditive"));
  if (view.split) out.push(t(view.splitWhy === "scale" ? "ed.combo.splitScale" : "ed.combo.split"));
  return out;
}

/** Столбцы списком с видом: порядок, предел, «Прочее», формат, цвет, цель, правила (значок вместе с цветом). */
function barsSvgLook(chart: Chart, columns: ResultColumn[], rows: Cell[][], lang: Lang, inc: boolean[], note: string, notes: string[]): string {
  const r = resolveColumns(chart, columns);
  const yi = r.y[0] ?? 1, col = columns[yi]!, look = chart.look;
  const xlab = makeLabeler(columns, rows, r.x, lang);
  const vals = rows.map((row) => Number(row[yi]));
  const goal = goalInfo(look, undefined), g = goal ? Number(goal.value) : NaN;
  const mx = Math.max(0, ...vals, Number.isFinite(g) ? g : 0), mn = Math.min(0, ...vals, Number.isFinite(g) ? g : 0), sp = mx - mn || 1;
  const L = 170, R = 150, W = PAGE_WIDTH - L - R, RH = 26, top = col.unit ? 22 : 6;
  const zero = L + (-mn / sp) * W;
  const sc = signColors(vals), own = look?.colors?.[col.name];
  const fill = own ? colorHex(own, fileStyle) : sc.pos;
  const parts: string[] = [];
  if (col.unit) parts.push(`<text x="${L}" y="14" font-size="12" fill="${LIGHT.mut}">${esc(col.unit)}</text>`);
  rows.forEach((row, i) => {
    const y = top + i * RH, v = vals[i]!, w = (Math.abs(v) / sp) * W, neg = v < 0;
    const mark = ruleFor(look?.rules, col.name, row[yi]);
    const label = (mark ? mark.icon + " " : "") + (look?.labels === "none" ? "" : formatLook(row[yi], col.unit, look?.format, lang).short);
    parts.push(`<text x="${L - 10}" y="${y + 17}" font-size="13" text-anchor="end" fill="${LIGHT.ink}">${esc(xlab(row[r.x]))}</text>`);
    parts.push(`<rect x="${neg ? zero - w : zero}" y="${y + 4}" width="${w}" height="18" rx="3" fill="${neg ? sc.neg : fill}"${inc[i] ? ' opacity="0.35"' : ""}/>`);
    parts.push(`<text x="${neg ? zero - w - 6 : zero + w + 6}" y="${y + 17}" font-size="13" font-weight="600" text-anchor="${neg ? "end" : "start"}" fill="${LIGHT.ink}">${esc(label)}</text>`);
  });
  parts.push(`<line x1="${zero}" x2="${zero}" y1="${top - 2}" y2="${top + rows.length * RH}" stroke="#cbccd3"/>`);
  if (goal && Number.isFinite(g)) {
    const gx = L + ((g - mn) / sp) * W;
    parts.push(`<line x1="${gx}" x2="${gx}" y1="${top - 2}" y2="${top + rows.length * RH}" stroke="${LIGHT.ink}" stroke-dasharray="4 3"/>`);
    parts.push(`<text x="${gx + 4}" y="${top + rows.length * RH + 14}" font-size="12" fill="${LIGHT.ink}">${esc(goal.label ? `${goal.label}: ${formatLook(goal.value, col.unit, look?.format, lang).short}` : formatLook(goal.value, col.unit, look?.format, lang).short)}</text>`);
  }
  let yy = top + rows.length * RH + (goal ? 34 : 18); // под столбцами сначала подпись цели, пометки ниже неё
  for (const n of wrap([...(note ? [note] : []), ...notes], 72)) { parts.push(`<text x="${L}" y="${yy}" font-size="12" fill="${LIGHT.mut}">${esc(n)}</text>`); yy += 17; }
  const H = yy - 6;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${PAGE_WIDTH}" height="${H}" viewBox="0 0 ${PAGE_WIDTH} ${H}" font-family="system-ui, Segoe UI, sans-serif" role="img">${parts.join("")}</svg>`;
}

/** Крупное число со своим видом: формат, правило и цель те же, что на экране. Без вида хватает таблицы под ним. */
function numberSvg(chart: Chart, columns: ResultColumn[], rows: Cell[][], lang: Lang): string | null {
  const look = chart.look;
  if (!look || rows.length !== 1) return null;
  const yi = resolveColumns(chart, columns).y[0] ?? 0, col = columns[yi], v = rows[0]![yi];
  if (!col || v == null) return null;
  const f = formatLook(v, col.unit, look.format, lang), mark = ruleFor(look.rules, col.name, v), g = goalInfo(look, v);
  const TONE = { good: "#0f7a45", warn: "#8a5a00", bad: "#b3322c", accent: LIGHT.pos };
  const parts = [`<text x="0" y="30" font-size="28" font-weight="600" fill="${LIGHT.ink}">${mark ? `<tspan fill="${TONE[mark.tone]}">${mark.icon} </tspan>` : ""}${esc(f.short + (f.unit ? ` ${f.unit}` : ""))}</text>`];
  if (g) {
    const off = g.deviation == null ? "" : ` ${g.deviation.startsWith("-") ? "▼ −" : "▲ +"}${formatLook(g.deviation.replace("-", ""), col.unit, look.format, lang).short}`;
    parts.push(`<text x="0" y="52" font-size="12" fill="${LIGHT.mut}">${esc(t("ed.goal.line", { label: g.label || t("ed.goal.default"), value: formatLook(g.value, col.unit, look.format, lang).short }) + off)}</text>`);
  }
  const H = g ? 60 : 40;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${PAGE_WIDTH}" height="${H}" viewBox="0 0 ${PAGE_WIDTH} ${H}" font-family="system-ui, Segoe UI, sans-serif" role="img">${parts.join("")}</svg>`;
}

/** SVG-картинка графика или null, если вид не рисуется картинкой (число без своего вида, таблица, сводная). Старый график без look рисуется как раньше. */
export function chartSvg(chart0: Chart | undefined, columns0: ResultColumn[], rows: Cell[][], lang: Lang, span?: Span, opts?: ExportOpts): string | null {
  const { chart, columns } = chart0 ? named(chart0, columns0) : { chart: chart0, columns: columns0 };
  useFileStyle(opts?.style);
  if (chart?.type === "number") return numberSvg(chart, columns, rows, lang);
  if (!chart || chart.type === "table" || chart.type === "pivot" || (rows.length === 0 && chart.type !== "histogram")) return null;
  const cut = partOf(rows, opts) === "loaded";
  if ((needsLook(chart) || cut || pieFolds(chart, columns, rows, partOf(rows, opts)) || unitSplit(chart, columns, rows)) && chart.type !== "heat") return chartSvgLook(chart, columns, rows, lang, span, opts);
  const r = resolveColumns(chart, columns);
  // неполные отрезки времени: так же, как на экране (бледнее или пунктиром) и одна строка под графиком
  const step = columns[r.x]?.dateStep;
  const segs = incompleteSegments(rows.map((row) => (typeof row[r.x] === "string" ? (row[r.x] as string) : null)), step, span ?? {});
  const inc = segs.map((x) => !!x);
  const note = chart.type === "pie" || chart.type === "scatter" ? "" : incompleteNote(segs, step, span ?? {}, lang);
  if (chart.type === "bar" && r.y.length === 1 && r.series < 0 && chart.look?.horizontal !== false) return barsSvg(chart, columns, rows, lang, inc, note);
  const height = (chart.type === "pie" ? 300 : 320) + (note ? 22 : 0);
  const c = echarts.init(null, undefined, { renderer: "svg", ssr: true, width: PAGE_WIDTH, height });
  try {
    const option = buildOption(chart, columns, rows, LIGHT, lang, false, inc) as Record<string, unknown>;
    (option.textStyle as Record<string, unknown>).fontFamily = "Segoe UI, system-ui, sans-serif"; // файл читают без шрифтов окна
    const unit = unitOf(columns, chart);
    if (unit) {
      if (chart.type === "pie") option.title = { text: unit, left: 8, top: 4, textStyle: { fontSize: 12, fontWeight: "normal", color: LIGHT.mut } };
      else if (option.yAxis && !Array.isArray(option.yAxis)) option.yAxis = { ...(option.yAxis as object), name: unit, nameTextStyle: { color: LIGHT.mut, align: "left" } };
    }
    if (note) option.graphic = [{ type: "text", left: 8, bottom: 2, style: { text: note, fill: LIGHT.mut, fontSize: 12 } }];
    option.animation = false;
    option.tooltip = undefined; // подсказки нужны только на экране
    option.aria = undefined;
    c.setOption(option as never);
    return forFile(c.renderToSVGString());
  } finally {
    c.dispose();
  }
}

/** Путь для графиков с видом и новых видов: тот же buildView, что на экране, светлая тема, без подсказок. */
function chartSvgLook(chart: Chart, columns: ResultColumn[], rows: Cell[][], lang: Lang, span: Span | undefined, opts: ExportOpts | undefined): string | null {
  const r = resolveColumns(chart, columns);
  const step = columns[r.x]?.dateStep;
  const incFor = (rs: Cell[][]) => incompleteSegments(rs.map((row) => (typeof row[r.x] === "string" ? (row[r.x] as string) : null)), step, span ?? {}).map((x) => !!x);
  const partial = partOf(rows, opts);
  const arranged = arrangeRows(chart, columns, rows, { otherLabel: t("ed.other"), partial });
  const cutNote = partial === "loaded" && !["histogram", "waterfall"].includes(chart.type) ? [t("chart.partial", { n: rows.length, total: opts!.total!, rest: opts!.total! - rows.length })] : [];
  const yUnit = columns[r.y[0] ?? 0]?.unit;
  const noInc = chart.type === "pie" || chart.type === "scatter" || ["funnel", "waterfall", "histogram", "map", "combo"].includes(chart.type);
  const segs = incompleteSegments(arranged.rows.map((row) => (typeof row[r.x] === "string" ? (row[r.x] as string) : null)), step, span ?? {});
  const incNote = noInc ? "" : incompleteNote(segs, step, span ?? {}, lang);
  if (chart.type === "bar" && r.y.length === 1 && r.series < 0 && chart.look?.horizontal !== false) {
    const v = buildView(chart, columns, rows, LIGHT, lang, { theme: fileStyle, width: PAGE_WIDTH, incompleteFor: incFor, otherLabel: t("ed.other"), partial });
    return barsSvgLook(chart, columns, v.rows, lang, segs.map((x) => !!x), incNote, [...viewNotes(v, lang, yUnit), ...cutNote]);
  }
  const base = chart.type === "pie" ? 300 : chart.type === "map" ? 340 : 320;
  const view = buildView(chart, columns, rows, LIGHT, lang, { theme: fileStyle, width: PAGE_WIDTH, height: base, incompleteFor: incFor, bins: opts?.bins ?? null, wf: opts?.wf ?? null, otherLabel: t("ed.other"), partial });
  if (!view.option) return null;
  const lines = wrap([...(incNote ? [incNote] : []), ...viewNotes(view, lang, yUnit), ...cutNote], 92);
  const height = base + lines.length * 17 + (lines.length ? 6 : 0);
  const c = echarts.init(null, undefined, { renderer: "svg", ssr: true, width: PAGE_WIDTH, height });
  try {
    const option = view.option as Record<string, unknown>;
    (option.textStyle as Record<string, unknown>).fontFamily = "Segoe UI, system-ui, sans-serif";
    // сетка и подписи занимают только верхние base точек: пометки идут под ними
    const bump = lines.length * 17 + (lines.length ? 6 : 0);
    const fix = (g: Record<string, unknown>) => ({ ...g, bottom: ((g.bottom as number | undefined) ?? 28) + bump });
    if (option.grid && !Array.isArray(option.grid)) option.grid = fix(option.grid as Record<string, unknown>);
    if (Array.isArray(option.grid) && option.grid.length) { const gs = option.grid as Record<string, unknown>[]; option.grid = gs.map((g, i) => (i === gs.length - 1 ? fix(g) : g)); }
    if (option.legend && !Array.isArray(option.legend)) option.legend = { ...(option.legend as object), bottom: ((option.legend as { bottom?: number }).bottom ?? 0) + bump };
    const unit = yUnit ?? "";
    if (unit && option.yAxis && !Array.isArray(option.yAxis) && !(option.yAxis as { name?: string }).name && chart.type !== "histogram") option.yAxis = { ...(option.yAxis as object), name: unit, nameTextStyle: { color: LIGHT.mut, align: "left" } };
    if (lines.length) option.graphic = lines.map((tx, i) => ({ type: "text", left: 8, bottom: 2 + (lines.length - 1 - i) * 17, style: { text: tx, fill: LIGHT.mut, fontSize: 12 } }));
    option.animation = false;
    option.tooltip = undefined;
    option.aria = undefined;
    c.setOption(option as never);
    return forFile(c.renderToSVGString());
  } finally {
    c.dispose();
  }
}

void PALETTE; void isPlainLook;

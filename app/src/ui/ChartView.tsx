import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef, useState } from "react";
import { MAX_CHART_ROWS, loadRows } from "../lib/allRows";
import { call, toRpcError } from "../api/client";
import type { Bins, Cell, Chart, Comparison, ResultInfo, RpcError, State, Waterfall } from "../api/types";
import { getLang, t } from "../i18n";
import { isBars, makeLabeler, mixedUnits, resolveColumns, rowCap } from "../lib/chartOption";
import { type View, buildView, markRunning, categoryOf, needsAllRows, pointAt } from "../lib/chartKinds";
import { type ChartTheme, currentStyle } from "../lib/style";
import { useKinds } from "../lib/echartsUse";
import { PALETTE, colorHex, formatLook, goalInfo, ruleFor } from "../lib/look";
import { loadWorld } from "../lib/worldMap";
import { openPassport } from "../store/actions";
import { dayOf, incompleteNote, incompleteSegments, type Span } from "../lib/incomplete";
import { named, namer } from "../lib/names";
import { ErrorBox, Icon, Num, Skeleton, fmtValue, wordUnit } from "./kit";
import { PivotView } from "./PivotView";
import { ResultTable } from "./ResultTable";

useKinds(CanvasRenderer);

/** Цвет из переменной страницы. light-dark() холст не понимает, поэтому берём вычисленный цвет. */
const css = (n: string, at?: HTMLElement | null) => {
  const el = document.createElement("span");
  el.style.color = `var(${n})`;
  (at ?? document.body).appendChild(el);
  const c = getComputedStyle(el).color;
  el.remove();
  return c;
};

export const currentTheme = currentStyle;

/** Строки результата для графика: первые `limit`, большие числа — несколькими страницами. */
export function useRows(project: string, result: ResultInfo | null, limit = 200, preview?: Cell[][]) {
  const [rows, setRows] = useState<Cell[][] | null>(preview ?? null);
  const [index, setIndex] = useState<number[] | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!result) { setRows(null); return; }
    if (preview) { setRows(preview); return; }
    let dead = false;
    setErr(null);
    loadRows(project, result.ref, limit)
      .then((r) => { if (!dead) { setRows(r.rows); setIndex(r.index); } })
      .catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [project, result?.ref, limit, tick, preview]); // eslint-disable-line react-hooks/exhaustive-deps
  return { rows, index, err, retry: () => setTick((x) => x + 1) };
}

/** Границы гистограммы считает служба по всем строкам результата. */
function useBins(project: string, result: ResultInfo, chart: Chart) {
  const [bins, setBins] = useState<Bins | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const on = chart.type === "histogram";
  const column = chart.y[0] ?? "";
  useEffect(() => {
    if (!on) return;
    let dead = false;
    setErr(null);
    call("result.bins", { project, ref: result.ref, column, ...(chart.bins ? { bins: chart.bins } : {}) }).then((b) => { if (!dead) setBins(b); }).catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [on, project, result.ref, column, chart.bins]);
  return { bins: on ? bins : null, err };
}

/** Водопад: слагаемые, итог и сверку считает служба по всем строкам результата. */
function useWaterfall(project: string, result: ResultInfo, chart: Chart) {
  const [wf, setWf] = useState<Waterfall | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const on = chart.type === "waterfall";
  const x = chart.x ?? "", value = chart.y[0] ?? "", total = chart.total;
  useEffect(() => {
    if (!on) return;
    let dead = false;
    setErr(null);
    call("result.waterfall", { project, ref: result.ref, x, value, ...(total ? { total } : {}) }).then((b) => { if (!dead) setWf(b); }).catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [on, project, result.ref, x, value, total]);
  return { wf: on ? wf : null, err };
}

/** Контуры стран грузятся лениво и только для карты. */
function useWorld(on: boolean) {
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => { if (on) loadWorld().then(() => setReady(true)).catch(() => setFailed(true)); }, [on]);
  return { ready: on ? ready : true, failed };
}

/** Точка графика, по которой щёлкнули. row — номер строки результата (−1: «Прочее», строки в результате нет). */
export interface Point { row: number; column: string; xColumn: string; xValue: Cell; label: string; value: Cell; at?: { x: number; y: number } }
/** Экран может взять щелчок себе (дашборд: отбор), тогда паспорт открывается из меню. */
export interface PointApi {
  onPoint: (p: Point) => void; onMenu?: (p: Point) => void;
  picked?: { column: string; value: Cell } | null;
}

function EChart({ chart, result, view, rows, state, height, point, theme }: { chart: Chart; result: ResultInfo; view: View; rows: Cell[][]; state: State | "stale"; height?: number; point?: PointApi; theme: ChartTheme }) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const pointRef = useRef(point);
  pointRef.current = point;
  const lang = getLang();
  useEffect(() => {
    const c = echarts.init(el.current!, undefined, { renderer: "canvas" });
    inst.current = c;
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current!);
    return () => { ro.disconnect(); c.dispose(); };
  }, []);
  const r = resolveColumns(chart, result.columns);
  const pointOf = (p: unknown, ev?: MouseEvent): Point | null => {
    const q = p as { dataIndex?: number; name?: string; seriesName?: string };
    const nm = named(chart, result.columns);
    const hit = pointAt(nm.chart, nm.columns, rows, q, lang);
    const a = hit ? view.order[hit.row] : null;
    if (!hit || a == null) return null;
    const xv = rows[hit.row]?.[r.x] ?? null;
    return { row: a, column: result.columns[hit.column]!.name, xColumn: result.columns[r.x]!.name, xValue: xv, label: String(q.name ?? xv ?? ""), value: rows[hit.row]?.[hit.column] ?? null, ...(ev ? { at: { x: ev.clientX, y: ev.clientY } } : {}) };
  };
  useEffect(() => {
    const c = inst.current!;
    if (!view.option) return;
    const opt = point?.picked ? markPicked(view.option, categoryOf(chart, result.columns, rows, point.picked.value, lang), point.picked.column === result.columns[r.x]?.name) : view.option;
    c.setOption(opt as never, true);
    c.off("click"); c.off("contextmenu");
    c.on("click", (p: unknown) => {
      const pt = pointOf(p);
      if (!pt) return;
      if (pointRef.current) { pointRef.current.onPoint(pt); return; }
      if (pt.row >= 0) openPassport({ ref: result.ref, column: pt.column, row: pt.row });
    });
    c.on("contextmenu", (p: unknown) => {
      const ev = (p as { event?: { event?: MouseEvent } }).event?.event;
      const pt = pointOf(p, ev);
      if (pt && pointRef.current?.onMenu) { ev?.preventDefault(); pointRef.current.onMenu(pt); }
    });
  }, [view, result, rows, lang, theme, state, height, point?.picked?.value]); // eslint-disable-line react-hooks/exhaustive-deps
  const name = namer(chart, result.columns)(result.columns[r.y[0] ?? 0]?.name ?? "");
  return <div ref={el} className="echart" style={height ? { height } : undefined} role="img" aria-label={t("chart.aria", { type: t(`chart.${chart.type}` as never), name })} />;
}

/** Выбранное значение: у столбцов остальные бледнее, у линии — вертикальная черта. */
function markPicked(option: Record<string, unknown>, at: number, mine: boolean): Record<string, unknown> {
  if (!mine || at < 0) return option;
  const series = (option.series as Record<string, unknown>[] | undefined)?.map((s) => {
    if (s.type !== "bar" || !Array.isArray(s.data)) return s;
    return { ...s, data: (s.data as unknown[]).map((v, i) => (i === at || v == null ? v : { ...(typeof v === "object" ? (v as object) : { value: v }), itemStyle: { opacity: 0.35, borderRadius: [3, 3, 0, 0] } })) };
  });
  return series ? { ...option, series } : option;
}

/** Длинная подпись последней точки («неделя с 22.07.2024») шире своего места: справа оставляем поле, иначе её обрезает край. */
export function roomForLast(view: View, width: number): void {
  const o = view.option as { grid?: { right?: number }; xAxis?: { type?: string; data?: unknown[] } } | null;
  const cats = o?.xAxis?.type === "category" ? o.xAxis.data : undefined;
  if (!o?.grid || Array.isArray(o.grid) || !cats || cats.length < 2) return;
  const last = String((cats[cats.length - 1] as { value?: unknown })?.value ?? cats[cats.length - 1] ?? "").length;
  const need = Math.min(64, Math.ceil(last * 3.2 - width / cats.length / 2 + 6));
  if (typeof (o.grid.right ?? 16) === "number" && need > (o.grid.right ?? 16)) o.grid = { ...o.grid, right: need };
}

/** Невысокая плитка: поля вокруг осей сжаты, высоту получает сам график. Подписанные оси и линия цели остаются с прежними полями. */
export function tightGrid(view: View, c: Chart): void {
  const o = view.option as { grid?: { top?: number; bottom?: number }; legend?: Record<string, unknown> } | null;
  if (!o?.grid || Array.isArray(o.grid) || !["line", "area", "stacked", "bar"].includes(c.type) || c.look?.xTitle || c.look?.yTitle || c.look?.goal) return;
  const below = !!o.legend && o.legend.orient !== "vertical";
  o.grid = { ...o.grid, top: c.look?.labels && c.look.labels !== "none" ? 20 : 10, bottom: below ? 24 : 4 };
  if (below) o.legend = { ...o.legend, bottom: 0, itemHeight: 8, itemWidth: 18, padding: [2, 4] };
}

/** Круг в узкой плитке: место делится между ним и подписями, чтобы они не накладывались. */
export function fitPie(view: View, c: Chart, width: number, height: number): void {
  const o = view.option as { legend?: Record<string, unknown>; series?: Record<string, unknown>[] } | null;
  if (c.type !== "pie" || width >= 440 || o?.legend?.orient !== "vertical" || !o.series?.[0]) return;
  const names = Math.max(60, Math.min(120, width * 0.36)), left = width - names - 48; // 48: значок подписи, отступы, стрелки листания
  const r = Math.max(24, Math.min(left / 2 - 4, height * 0.42));
  o.legend = { ...o.legend, itemWidth: 14, itemHeight: 10, textStyle: { ...(o.legend.textStyle as object), width: names } };
  o.series[0] = { ...o.series[0], center: [r + 4, "50%"], radius: [Math.round(r * 0.56), Math.round(r)] };
}

/** Столбцы-отклонения, как в макете: каждый столбец открывает паспорт (в дашборде — отбирает). Компактный вид: название, полоса и значение в своих колонках. */
function Bars({ chart, result, rows, order, state, compact, incomplete, running, point, theme }: { chart: Chart; result: ResultInfo; rows: Cell[][]; order: number[]; state: State | "stale"; compact?: boolean; incomplete?: boolean[]; running?: boolean[]; point?: PointApi; theme: ChartTheme }) {
  const r = resolveColumns(chart, result.columns);
  const yi = r.y[0] ?? 1;
  const col = result.columns[yi]!;
  const lang = getLang();
  const look = chart.look;
  const xlab = makeLabeler(result.columns, rows, r.x, lang);
  const vals = rows.map((row) => Number(row[yi]));
  const goal = goalInfo(look, undefined);
  const g = goal ? Number(goal.value) : NaN;
  const mx = Math.max(0, ...vals, Number.isFinite(g) ? g : 0), mn = Math.min(0, ...vals, Number.isFinite(g) ? g : 0), sp = mx - mn || 1, L = compact ? 0 : 28, W = compact ? 100 : 54, z = L + (-mn / sp) * W;
  const xName = result.columns[r.x]!.name;
  const colorKey = look?.colors?.[col.name];
  return (
    <div className={`bars ${compact ? "c" : ""} ${vals.some((v) => v < 0) ? "signed" : ""}`} style={{ ["--z" as string]: `${z}%` }} role="list" aria-label={xName}>
      {rows.map((row, i) => {
        const p = (Math.abs(vals[i]!) / sp) * W, neg = vals[i]! < 0;
        const lf = look?.format ? formatLook(row[yi], col.unit, look.format, lang) : null;
        const v = lf ?? fmtValue(row[yi] ?? null, col.unit);
        const label = xlab(row[r.x]);
        const other = order[i] === -1;
        const picked = !!point?.picked && point.picked.column === xName && point.picked.value === row[r.x];
        const dim = !!point?.picked && !picked;
        const mark = ruleFor(look?.rules, col.name, row[yi]);
        const pt = (e?: React.MouseEvent): Point => ({ row: order[i] ?? i, column: col.name, xColumn: xName, xValue: row[r.x] ?? null, label, value: row[yi] ?? null, ...(e ? { at: { x: e.clientX, y: e.clientY } } : {}) });
        const val = look?.labels === "none" ? "" : v.short;
        return (
          <button key={i} role="listitem" className={`bar ${picked ? "picked" : ""}`} title={`${label}: ${v.full}`} aria-pressed={point ? picked : undefined}
            aria-label={`${label}: ${v.full}${mark ? ", " + t(`ed.tone.${mark.tone}` as never) : ""}. ${point ? t("ed.pick.hint") : t("passport.open")}`}
            disabled={other && !point} onClick={(e) => { if (other) return; if (point) point.onPoint(pt(e)); else openPassport({ ref: result.ref, column: col.name, row: order[i] ?? i }); }}
            onContextMenu={(e) => { if (point?.onMenu && !other) { e.preventDefault(); point.onMenu(pt(e)); } }}>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}{running?.[i] && <span className="mut sm"> · {t("incomplete.badge")}</span>}</span>
            <span className="trk">
              <i className={neg ? "neg" : ""} style={{ width: `${p}%`, left: `${neg ? z - p : z}%`, ...(colorKey ? { background: colorHex(colorKey, theme) } : {}), opacity: incomplete?.[i] ? 0.35 : dim ? 0.4 : undefined }} />
              {goal && Number.isFinite(g) && <u className="goal" style={{ left: `${L + ((g - mn) / sp) * W}%` }} title={`${goal.label || t("ed.goal.default")}: ${goal.value}`} />}
              {!compact && <b className="num" style={neg ? { right: `${100 - z + p}%` } : { left: `${z + p}%` }}>{mark && <span className={`rule ${mark.rule.tone}`}>{mark.icon} </span>}{val}</b>}
            </span>
            {compact && <b className="num val">{mark && <span className={`rule ${mark.rule.tone}`}>{mark.icon} </span>}{val}</b>}
          </button>
        );
      })}
      {goal && Number.isFinite(g) && <p className="mut sm goalkey" role="note"><i aria-hidden="true" />{t("ed.goal.line", { label: goal.label || t("ed.goal.default"), value: formatLook(goal.value, col.unit, look?.format, lang).full })}</p>}
      <span className="sr">{t(`state.${state}` as never)}</span>
    </div>
  );
}

/** Таблица с заливкой: столбцы — x, строки — series, значение — y[0]. Чем насыщеннее, тем больше. Правила раскраски дают значок и цвет. */
function Heat({ chart, result, rows, index, state }: { chart: Chart; result: ResultInfo; rows: Cell[][]; index?: number[] | null; state: State | "stale" }) {
  const r = resolveColumns(chart, result.columns);
  const yi = r.y[0] ?? 1, col = result.columns[yi]!;
  const si = r.series;
  const lang = getLang();
  const xl = makeLabeler(result.columns, rows, r.x, lang);
  const xs: string[] = [], ys: string[] = [];
  const at = new Map<string, number>();
  rows.forEach((row, i) => {
    const x = xl(row[r.x]), y = si >= 0 ? String(row[si] ?? "") : "";
    if (!xs.includes(x)) xs.push(x);
    if (!ys.includes(y)) ys.push(y);
    at.set(`${y}\u0001${x}`, i);
  });
  const vals = rows.map((row) => Number(row[yi])).filter((v) => Number.isFinite(v));
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  return (
    <table className="heat" aria-label={col.name}>
      <thead><tr><th />{xs.map((x) => <th key={x} className="e">{x}</th>)}</tr></thead>
      <tbody>
        {ys.map((y) => (
          <tr key={y}>
            <td>{y}</td>
            {xs.map((x) => {
              const i = at.get(`${y}\u0001${x}`);
              if (i === undefined) return <td key={x} />;
              const v = rows[i]![yi] ?? null, k = Math.round(12 + ((Number(v) - lo) / span) * 78), f = chart.look?.format ? formatLook(v, col.unit, chart.look.format, lang) : fmtValue(v, col.unit);
              const mark = ruleFor(chart.look?.rules, col.name, v);
              return (
                <td key={x}>
                  <i className={mark ? `rl ${mark.rule.tone}` : ""} style={mark ? undefined : { background: `color-mix(in oklab,var(--s1) ${k}%,var(--up))`, color: k > 58 ? "var(--onfill)" : "var(--ink)" }}>
                    <button className="num" style={{ font: "inherit", textAlign: "end" }} title={f.full} aria-label={`${y}, ${x}: ${f.full}${mark ? ", " + t(`ed.tone.${mark.tone}` as never) : ""}. ${t("passport.open")}`}
                      onClick={() => openPassport({ ref: result.ref, column: col.name, row: index?.[i] ?? i })}>{mark ? mark.icon + " " : ""}{f.short}</button>
                  </i>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
      <caption className="sr">{t(`state.${state}` as never)}</caption>
    </table>
  );
}

/** Линия прошлого периода (пунктиром, серым) по местам нынешнего: значения даёт служба, окно их не считает. */
export function addPrevious(view: View, c: Chart, compare: Comparison | undefined, xi: number, lang: "ru" | "en", mut: string): void {
  const pts = compare?.points;
  const opt = view.option as { series?: Record<string, unknown>[]; legend?: unknown; tooltip?: Record<string, unknown>; grid?: { bottom?: number } } | null;
  if (!pts || !opt?.series || (c.type !== "line" && c.type !== "area") || view.split || view.unitSplit || c.series) return; // reason при готовых точках — пояснение службы, а не отказ; у рядов по значениям мест на оси меньше, чем строк
  const at = new Map(pts.map((p) => [String(p.x), p.y]));
  const data = view.rows.map((row) => { const v = at.get(String(row[xi])); return v == null || v === "" ? null : Number(v); });
  if (data.every((v) => v == null)) return;
  const label = compare!.label;
  opt.series = [...opt.series, { name: label, type: "line", data, symbol: "none", color: mut, lineStyle: { width: 1.5, type: "dashed", color: mut }, z: 1 }];
  const names = [...new Set(opt.series.map((s) => String(s.name ?? "")))];
  if (!opt.legend) opt.legend = { type: "scroll", bottom: 0, data: names, textStyle: { color: mut } };
  else { const lg = opt.legend as { data?: string[]; type?: string }; lg.data = names; lg.type = "scroll"; } // в узкой плитке легенда листается, а не режется
  if (opt.grid && !Array.isArray(opt.grid)) opt.grid = { ...opt.grid, bottom: Math.max(opt.grid.bottom ?? 28, 40) }; // легенда не налезает на подписи оси
  const tip = opt.tooltip;
  const f = tip?.formatter as ((ps: unknown) => string) | undefined;
  if (tip && f) tip.formatter = (ps: { seriesName: string; marker: string; value: unknown }[] | { seriesName: string; marker: string; value: unknown }) => {
    const list = Array.isArray(ps) ? ps : [ps];
    const main = list.filter((p) => p.seriesName !== label), cmp = list.find((p) => p.seriesName === label);
    const html = f(main.length ? main : list);
    return cmp && cmp.value != null && main.length ? `${html}<br/>${cmp.marker}${label}: ${formatLook(String(cmp.value), null, undefined, lang).full}` : html;
  };
}

const noteText = (n: View["notes"][number]): string => {
  switch (n.key) {
    case "axis_not_zero": return t("ed.note.axisNotZero");
    case "axis_clipped": return t("ed.note.axisClipped");
    case "axis_rejected": return t("ed.note.axisRejected");
    case "labels_thinned": return t("ed.note.labelsThinned");
    case "more_hidden": return t("ed.note.moreHidden", { n: n.n ?? 0 });
    case "other_why": return t(n.why === "units" ? "ed.note.otherUnits" : "ed.note.otherNotAdditive");
    case "units_split": return t("ed.units.split");
    case "units_hidden": return t("ed.units.hidden", { n: n.n ?? 0 });
    case "partial_rows": return t("ed.note.partialRows");
  }
};

const Warn = ({ children }: { children: React.ReactNode }) => <p className="warnline" role="note"><i className="d no" aria-hidden="true" />{children}</p>;

export function ChartView({ chart, result, project, state, rows, onRerun, height, compact, maxRows, span, point, compare, hero }: { hero?: boolean; chart: Chart | undefined; result: ResultInfo; project: string; state: State | "stale"; rows?: Cell[][] | null; onRerun?: () => void; height?: number; compact?: boolean; maxRows?: number; span?: Span; point?: PointApi; compare?: Comparison }) {
  const c: Chart = chart ?? { type: "table", y: [] };
  const noRows = c.type === "table" || c.type === "histogram" || c.type === "pivot" || c.type === "waterfall";
  const all = needsAllRows(c);
  const own = useRows(project, noRows || rows ? null : result, all ? MAX_CHART_ROWS : 200);
  const data = rows ?? own.rows;
  const { bins, err: binsErr } = useBins(project, result, c);
  const { wf: wfData, err: wfErr } = useWaterfall(project, result, c);
  const world = useWorld(c.type === "map");
  const [holder, setHolder] = useState<HTMLDivElement | null>(null); // не useRef: до данных вместо графика стоит заглушка, и мерить нечего
  const [extra, setExtra] = useState(0); // высота пояснений вокруг графика: её вычитаем из высоты плитки, чтобы они не уходили под край
  const [width, setWidth] = useState(600);
  useEffect(() => {
    const e = holder;
    if (!e) return;
    const measure = () => {
      setWidth(e.clientWidth || 600);
      const g = e.querySelector<HTMLElement>(":scope > .echart");
      setExtra(g ? Math.max(0, e.offsetHeight - g.offsetHeight) : 0);
    };
    const ro = new ResizeObserver(measure);
    ro.observe(e); measure();
    return () => ro.disconnect();
  }, [holder, c.type]);
  const fit = height ? Math.max(Math.min(120, height), height - extra) : height;
  const [sys, setSys] = useState(0);
  useEffect(() => { const f = () => setSys((x) => x + 1); addEventListener("provenum-style", f); return () => removeEventListener("provenum-style", f); }, []);
  void sys; // смена стиля перекрашивает открытый график
  const theme: ChartTheme = hero && currentStyle() === "signal" ? "hero" : currentStyle();
  if (c.type === "table") return <ResultTable result={result} project={project} onRerun={onRerun} state={state} height={height} label={namer(c, result.columns)} />;
  if (c.type === "pivot") return <PivotView chart={c} result={result} project={project} state={state} height={height} />;
  if (own.err) return <ErrorBox error={own.err} onRetry={own.retry} />;
  if (binsErr || wfErr) return <ErrorBox error={(binsErr ?? wfErr)!} />;
  if (c.type !== "histogram" && c.type !== "waterfall" && !data) return <Skeleton lines={3} />;
  if (c.type === "waterfall" && !wfData) return <Skeleton lines={3} />;
  if (c.type !== "histogram" && c.type !== "waterfall" && data!.length === 0) return <p className="mut">{t("chart.empty")}</p>;
  const lang = getLang();
  if (c.type === "number") {
    const r = resolveColumns(c, result.columns);
    const yi = r.y[0] ?? 0;
    const unit = result.columns[yi]?.unit;
    const v = fmtValue(data![0]?.[yi] ?? null, unit);
    const lf = c.look?.format ? formatLook(data![0]?.[yi], unit, c.look.format, lang) : null;
    const gi = goalInfo(c.look, data![0]?.[yi]);
    const gv = gi ? formatLook(gi.value, unit, c.look?.format, lang) : null;
    return (
      <div>
        <p className="bigval num"><Num state={state} target={{ ref: result.ref, column: result.columns[yi]!.name, row: own.index?.[0] ?? 0 }} title={lf?.full ?? v.full}>{lf?.short ?? v.short}</Num>{(lf?.unit ?? v.unit) && <span className="mut sm"> {lf?.unit ?? v.unit}</span>}</p>
        {gi && gv && <p className="mut sm goalline">{t("ed.goal.line", { label: gi.label || t("ed.goal.default"), value: gv.short })}{gi.deviation != null && <b className="num"> {Number(gi.deviation) >= 0 ? "▲ +" : "▼ −"}{formatLook(gi.deviation.replace("-", ""), unit, c.look?.format, lang).short}{gi.percent != null ? ` (${Number(gi.percent) >= 0 ? "+" : "−"}${Math.abs(Number(gi.percent))} %)` : ""}</b>}</p>}
      </div>
    );
  }
  const rowsIn = data ?? [];
  if (c.type === "heat") return <Heat chart={c} result={result} rows={rowsIn} index={own.index} state={state} />;
  if (c.type === "map" && !world.ready) return <div aria-busy="true">{world.failed ? <ErrorBox error={{ code: "map_failed", message: t("ed.map.failed") }} /> : <Skeleton lines={4} />}</div>;
  if (c.type === "histogram" && !bins) return <Skeleton lines={3} />;
  const ry = resolveColumns(c, result.columns);
  const xStep = result.columns[ry.x]?.dateStep;
  const col0 = { ink: css("--ink", holder), mut: css("--mut", holder), line: css("--line", holder), pos: css("--pos", holder), neg: css("--neg", holder), card: css("--card", holder), palette: PALETTE[theme] };
  const when: Span = { ...span, today: dayOf(result.executedAt) };
  const nm = named(c, result.columns);
  const incompleteFor = (rs: Cell[][]) => incompleteSegments(rs.map((row) => (typeof row[ry.x] === "string" ? (row[ry.x] as string) : null)), xStep, when).map((x) => !!x);
  const cap = rowCap(c, result.columns, maxRows);
  const listy = c.type === "bar" || c.type === "stacked" || c.type === "pie";
  const sourceRows = listy ? rowsIn : rowsIn.slice(0, c.limit ? Infinity : cap);
  const view = buildView(nm.chart, nm.columns, sourceRows, col0, lang, { theme, width, height: fit, incompleteFor, bins, wf: wfData, otherLabel: t("ed.other"), partial: rowsIn.length < result.rows ? "loaded" : result.truncated ? "truncated" : undefined });
  const when0 = incompleteSegments(view.rows.map((row) => (typeof row[ry.x] === "string" ? (row[ry.x] as string) : null)), xStep, when);
  const xlab = makeLabeler(nm.columns, view.rows, ry.x, lang);
  markRunning(view, new Set(view.rows.filter((_, i) => when0[i]?.reasons.includes("now")).map((row) => xlab(row[ry.x]))), t("incomplete.badge"), col0.mut, width);
  addPrevious(view, c, compare, ry.x, lang, col0.mut);
  if (compact && fit && fit < 260) tightGrid(view, c);
  roomForLast(view, width);
  fitPie(view, c, width, fit ?? 300);
  let shown = view.rows, order = view.order, cut = 0;
  // компактный список столбцов ограничен высотой плитки: остальное счётчиком, а не молча
  if (isBars(c, result.columns) && maxRows && shown.length > maxRows) { cut = shown.length - maxRows; shown = shown.slice(0, maxRows); order = order.slice(0, maxRows); }
  const loaded = rowsIn.length;
  const rest = Math.max(0, result.rows - loaded) + view.hidden + cut;
  const skip = c.type === "histogram" || c.type === "map" || c.type === "funnel" || c.type === "waterfall" || c.type === "combo";
  const note = rest > 0 && c.type !== "histogram" ? (compact ? t("chart.more", { n: rest }) : t("chart.partial", { n: Math.max(0, loaded - view.hidden - cut), total: result.rows, rest })) : "";
  const segs = incompleteSegments(shown.map((row) => (typeof row[ry.x] === "string" ? (row[ry.x] as string) : null)), xStep, when);
  const incomplete = segs.map((x) => !!x);
  const incNote = c.type === "pie" || c.type === "scatter" || (skip && c.type !== "combo") ? "" : incompleteNote(segs, xStep, when, lang);
  const mixed = mixedUnits(c, result.columns);
  const unitWord = wordUnit(result.columns[ry.y[0] ?? 0]?.unit);
  const single = isBars(c, result.columns) && c.look?.horizontal !== false;
  const wf = view.waterfall;
  const yUnit = result.columns[ry.y[0] ?? 0]?.unit;
  const chartH = c.type === "map" ? fit ?? Math.max(160, Math.round(width / 2)) : fit;
  return (
    <div ref={setHolder}>
      {mixed && c.type !== "combo" && !view.unitSplit && <p className="note warning" role="note" style={{ marginTop: 0, marginBottom: 8, fontSize: compact ? 12.5 : undefined }}><Icon n="warning" /><span>{t("chart.mixed")}</span></p>}
      {unitWord && !skip && <p className="mut sm" style={{ margin: compact ? "0 4px 2px" : "0 6px 4px" }}>{t("chart.unit", { unit: unitWord })}</p>}
      {single ? <Bars chart={c} result={result} rows={shown} order={order} state={state} compact={compact} incomplete={incomplete} running={segs.map((x) => !!x?.reasons.includes("now"))} point={point} theme={theme} />
        : view.option ? <EChart chart={c} result={result} view={view} rows={shown} state={state} height={chartH} point={point} theme={theme} /> : view.refuse ? <Warn>{t(`ed.refuse.${view.refuse}` as never)}</Warn> : null}
      {wf?.mismatch != null && <Warn>{t("ed.wf.mismatch", { sum: formatLook(wf.sum, yUnit, undefined, lang).full, total: formatLook(wf.total, yUnit, undefined, lang).full, diff: formatLook(wf.mismatch, yUnit, undefined, lang).full })}</Warn>}
      {wf && wf.mismatch == null && !wf.computed && !wf.truncated && <p className="mut sm" role="note">{t("ed.wf.ok")}</p>}
      {wf?.computed && <p className="mut sm" role="note">{t("ed.wf.computed")}</p>}
      {(wf?.truncated || wf?.more) && <Warn>{t("ed.wf.truncated")}</Warn>}
      {wf?.note && <p className="mut sm" role="note">{wf.note}</p>}
      {view.binsNote?.truncated && <Warn>{t("ed.bins.truncated")}</Warn>}
      {view.binsNote && view.binsNote.nulls > 0 && <p className="mut sm" role="note">{t("ed.bins.nulls", { n: view.binsNote.nulls })}</p>}
      {view.unknownPlaces && view.unknownPlaces.length > 0 && <Warn>{t("ed.map.unknown", { list: view.unknownPlaces.slice(0, 12).join(", ") + (view.unknownPlaces.length > 12 ? ` … +${view.unknownPlaces.length - 12}` : "") })}</Warn>}
      {c.type === "map" && !view.refuse && <p className="mut sm" role="note">{t("ed.map.note")}</p>}
      {view.split && <p className="mut sm" role="note" title={t(view.splitWhy === "scale" ? "ed.combo.splitScale" : "ed.combo.split")}>{t(view.splitWhy === "scale" ? "ed.combo.scaleShort" : "ed.combo.unitsShort")}</p>}
      {view.notes.map((n) => <Warn key={n.key + (n.n ?? "")}>{noteText(n)}</Warn>)}
      {incNote && <Warn>{incNote}</Warn>}
      {note && !view.refuse && !view.notes.some((n) => n.key === "more_hidden") && <p className={`mut sm ${compact ? "" : "mt"}`} style={compact ? { padding: "2px 6px" } : undefined}>{note}</p>}
    </div>
  );
}

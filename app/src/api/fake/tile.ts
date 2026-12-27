// Подставная сборка плитки: те же правила видов, что в src/analyst/service/tile_svc.py, числа выдуманы.
import type { Analysis, Cell, Chart, ChartType, KindReason, ResultColumn, RpcError, Step, TileMade, TilePick } from "../types";
import { firstFree } from "../../lib/tiles";
import type { FakeCore } from "./index";
import { buildOptionsFor, hash, labelOf } from "./tables";
import { col, mkRes, mkStep, type PState } from "./engine";

export interface TileReq { project: string; dashboard: string; tile?: string; pick?: TilePick; sql?: string; source?: string; title?: string; page?: string; type?: ChartType }
const ALL: ChartType[] = ["number", "bar", "line", "area", "stacked", "pie", "table", "pivot", "heat", "funnel", "waterfall", "combo", "scatter", "histogram", "map"];
const bad = (message: string): RpcError => ({ code: "bad_request", message });

export function kinds(p: TilePick): Record<string, KindReason | null> {
  const time = !!p.grain, n = p.measures.length, axes = (time ? 1 : 0) + p.dims.length, add = p.measures.every((m) => m.agg === "sum" || m.agg === "count");
  const out: Record<string, KindReason | null> = Object.fromEntries(ALL.map((k) => [k, null]));
  const no = (why: KindReason, ...ks: ChartType[]) => ks.forEach((k) => { out[k] ??= why; });
  if (axes) no("hasSplit", "number"); else no("needsSplit", ...ALL.filter((k) => k !== "number" && k !== "table"));
  if (!time) no("needsDate", "line", "area");
  if (n < 2) no("needsTwo", "combo", "scatter"); else no("oneMeasure", "number", "pie", "funnel", "waterfall", "histogram", "map", "pivot", "heat", "stacked");
  if (axes > 1) no("oneSplit", "pie", "funnel", "waterfall", "combo", "scatter", "map", "histogram"); else no("needsSecond", "stacked", "pivot", "heat");
  if (axes > 2) no("tooMany", "line", "area", "stacked", "bar", "heat");
  if (n > 1 && axes > 1) no("oneMeasure", "line", "area", "bar");
  if (time) no("byDate", "pie", "funnel", "map");
  if (!add) no("notAdditive", "pie", "stacked", "funnel", "waterfall", ...(axes > 1 ? (["area"] as ChartType[]) : []));
  return out;
}
const auto = (p: TilePick): ChartType => { const axes = (p.grain ? 1 : 0) + p.dims.length; return !axes ? (p.measures.length > 1 ? "table" : "number") : axes > 2 ? "table" : p.grain ? "line" : p.dims.length === 2 ? "pivot" : "bar"; };
const mName = (m: TilePick["measures"][number]) => (m.column ? labelOf(m.column) + (m.agg === "sum" ? "" : `, ${{ avg: "среднее", min: "минимум", max: "максимум", count: "количество", distinct: "разных" }[m.agg]}`) : "Количество строк");

function chartOf(p: TilePick, type: ChartType): Chart {
  const y = p.measures.map(mName), axes = [...(p.grain ? ["период"] : []), ...p.dims.map(labelOf)];
  if (type === "number") return { type, y: y.slice(0, 1) };
  if (type === "table") return { type, y: [] };
  if (type === "pivot") return { type, rows: [axes[0]!], cols: [axes[1]!], y: y.slice(0, 1) };
  if (type === "combo") return { type, x: axes[0], y: y.slice(0, 1), lines: y.slice(1, 2) };
  if (type === "map") return { type, place: axes[0], y: y.slice(0, 1) };
  return { type, x: axes[0], y, ...(axes[1] ? { series: axes[1] } : {}), ...(type === "bar" && !p.grain && axes.length === 1 ? { limit: 10, other: true } : {}) };
}

export function saveTile(core: FakeCore, ps: PState, p: TileReq): TileMade {
  const d = ps.dashboards.find((x) => x.id === p.dashboard);
  if (!d) throw { code: "not_found", message: "Дашборда нет" } as RpcError;
  let tile = p.tile ? d.tiles.find((x) => x.id === p.tile) : undefined;
  if (p.tile && !tile) throw { code: "not_found", message: "Плитки нет" } as RpcError;
  const pick = p.pick ?? (p.sql ? null : tile?.pick ?? null);
  let note: TileMade["note"];
  const made: { type: ChartType } = { type: p.type ?? tile?.chart.type ?? "table" };
  core.mutate(ps, () => {
    let a: Analysis | undefined = ps.analyses.find((x) => x.id === `own-${d.id}`);
    if (!a) { a = { id: `own-${d.id}`, title: `Плитки дашборда: ${d.title}`, params: d.params, steps: [], state: "clean", stale: false, conversation: [] }; (a as Analysis & { forDashboard?: string }).forDashboard = d.id; ps.analyses.push(a); }
    let step: Step | undefined = tile && tile.analysisId === a.id ? a.steps.find((s) => s.id === tile!.stepId) : undefined;
    let chart: Chart, title = p.title ?? tile?.title ?? "";
    if (pick) {
      const src = ps.sources.find((s) => s.id === pick.source) ?? ps.sources[0]!;
      const o = buildOptionsFor(core, ps, src, pick.table);
      if (!pick.measures.length || pick.measures.length > 3 || pick.dims.length > 2) throw bad("Неверный выбор");
      const ks = kinds(pick), wish = p.type ?? tile?.chart.type, natural = auto(pick);
      let type = wish && !ks[wish] ? wish : natural;
      if (!p.type && tile?.pick && wish === auto(tile.pick)) type = natural;
      else if (!p.type && !tile) type = natural;
      if (wish && type !== wish && ks[wish]) note = { from: wish, to: type, why: ks[wish]! };
      made.type = type;
      chart = { ...chartOf(pick, type), ...(tile?.chart.look?.format ? { look: { format: tile.chart.look.format } } : {}) };
      const autoT = (q: TilePick) => mName(q.measures[0]!) + (q.grain ? " по времени" : "") + (q.dims.length ? ` по полю «${q.dims.map(labelOf).join("», «")}»` : "");
      if (!p.title && (!tile || !tile.pick || tile.title === autoT(tile.pick))) title = autoT(pick);
      if (!step) { step = mkStep(`s${a.steps.length + 1}`, title, "sql", { source: pick.source, author: "user", reviewed: true }); a.steps.push(step); }
      const units = pick.measures.map((m) => o.measures.find((x) => x.column === m.column)?.unit ?? null);
      const cols: ResultColumn[] = [...(pick.grain ? [col("период", "date", null, false, { dateStep: pick.grain === "day" ? undefined : pick.grain })] : []), ...pick.dims.map((c) => col(labelOf(c), "text")), ...pick.measures.map((m, i) => col(mName(m), "decimal", units[i] ?? null, false, { additive: m.agg === "sum" || m.agg === "count" }))];
      const names = [["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау"], ["Сайт", "Приложение", "Магазины"]];
      let keys: Cell[][] = pick.grain ? Array.from({ length: 12 }, (_, i) => [`2026-${String(i + 1).padStart(2, "0")}-01`]) : [[]];
      pick.dims.forEach((_, i) => { keys = keys.flatMap((k) => names[i]!.map((v) => [...k, v])); });
      const rows = keys.map((k) => [...k, ...pick.measures.map((m) => String(m.agg === "avg" ? 120 + (hash(k.join() + m.column) % 80) : 400000 + (hash(k.join() + (m.column ?? "")) % 900000)))] as Cell[]);
      const res = mkRes(ps, step.id, "gen", cols, rows, undefined, undefined, 90);
      step.sql = `SELECT ${[...(pick.grain ? [`date_trunc('${pick.grain}', ${pick.date}) AS "период"`] : []), ...pick.dims.map((c) => `${c} AS "${labelOf(c)}"`), ...pick.measures.map((m) => `${m.column ? `${m.agg}(${m.column})` : "count(*)"} AS "${mName(m)}"`)].join(",\n       ")}\nFROM ${pick.table}`;
      step.result = res.info; step.state = "clean"; step.title = title; step.chart = chart;
    } else if (p.sql) {
      if (!step) { step = mkStep(`s${a.steps.length + 1}`, title, "sql", { source: p.source ?? "local", author: "user", reviewed: true }); a.steps.push(step); }
      step.sql = p.sql; chart = { type: "table", y: [] }; made.type = "table";
      step.result = mkRes(ps, step.id, "gen", [col("итог", "decimal", null)], [["42"]], undefined, undefined, 40).info; step.state = "clean"; step.chart = chart;
    } else throw bad("Нечего собирать");
    if (!tile) {
      const [w, h] = made.type === "number" ? [3, 2] : [6, 4];
      const mates = d.tiles.filter((x) => !p.page || (x.page ?? d.pages?.[0]?.id) === p.page).map((x) => x.at);
      tile = { id: `n${++core.seq}`, at: { ...firstFree(mates, w, h), w, h }, params: {}, ignores: [], ...(p.page ? { page: p.page } : {}) } as unknown as typeof d.tiles[number];
      d.tiles.push(tile);
    }
    const res = ps.results.get(step.result!.ref)!;
    Object.assign(tile, { stepId: step.id, analysisId: a.id, title, chart, view: chart, result: step.result, state: "clean", stale: false, preview: Array.from({ length: Math.min(res.total, 12) }, (_, i) => res.rowAt(i)), pick: pick ?? undefined, kinds: pick ? kinds(pick) : undefined, ownSql: !pick });
    d.layout ??= 2;
  });
  core.emit({ type: "dashboard.changed", project: ps.path, dashboard: d.id });
  return { tile: tile!.id, type: made.type, calc: true, ...(note ? { note } : {}), dashboard: structuredClone(d) };
}

// @vitest-environment jsdom
// 0.4.1: ошибки 0.4.0 из docs/issues.md, часть графиков. Каждая проверка — случай, в котором 0.4.0 показывала неверное.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Cell, Chart, Comparison, ResultColumn, Waterfall } from "../api/types";
import { buildView, categoryOf, needsAllRows, pointAt, type ViewCtx } from "./chartKinds";
import { buildOption } from "./chartOption";
import { LIGHT, chartSvg } from "./exportChart";
import { switchType } from "./panelRules";

const pages: { offset: number; limit: number }[] = [];
vi.mock("../api/pages", () => ({ resultPage: async (p: { offset: number; limit: number }) => { pages.push(p); const n = Math.max(0, Math.min(p.limit, 2500 - p.offset)); return { ref: "r", offset: p.offset, rows: Array.from({ length: n }, (_, i) => [p.offset + i]), index: Array.from({ length: n }, (_, i) => p.offset + i), total: 2500 }; } }));

const c = (name: string, type: ResultColumn["type"], unit: string | null = null, extra: Partial<ResultColumn> = {}): ResultColumn => ({ name, type, unit, hidden: false, ...extra });
const ctx: ViewCtx = { theme: "signal", width: 600, height: 300 };
type Item = number | null | { value: number; label?: { position: string } };
type S = { name?: string; data: Item[] };
const val = (x: Item | undefined): number | null => (x == null ? null : typeof x === "object" ? x.value : x);

describe("ОШ-13: щелчок открывает то число, по которому щёлкнули", () => {
  const cols = [c("месяц", "text"), c("филиал", "text"), c("сумма", "decimal", null, { additive: true })];
  const rows: Cell[][] = [["янв", "А", "1"], ["янв", "Б", "2"], ["фев", "А", "3"], ["фев", "Б", "4"], ["мар", "Б", "6"]];
  it("разбивка на ряды: каждая нарисованная точка ведёт к своей строке", () => {
    for (const type of ["line", "area", "stacked"] as const) {
      const ch: Chart = { type, x: "месяц", y: ["сумма"], series: "филиал" };
      const series = buildOption(ch, cols, rows, LIGHT, "ru").series as S[];
      let seen = 0;
      for (const s of series) s.data.forEach((v, i) => {
        const hit = pointAt(ch, cols, rows, { dataIndex: i, seriesName: s.name }, "ru");
        const n = val(v);
        if (n == null || Number.isNaN(n)) expect(hit).toBeNull();
        else { seen++; expect(Number(rows[hit!.row]![hit!.column])).toBe(n); }
      });
      expect(seen).toBe(5);
      expect(categoryOf(ch, cols, rows, "мар", "ru")).toBe(2);
    }
  });
  it("несколько величин: колонка по имени ряда; прошлый период не щёлкается", () => {
    const cs = [c("м", "text"), c("план", "decimal"), c("факт", "decimal"), c("чек", "decimal")];
    const rs: Cell[][] = [["янв", "1", "2", "3"], ["фев", "4", "5", "6"]];
    const line: Chart = { type: "line", x: "м", y: ["план", "факт"] };
    expect(pointAt(line, cs, rs, { dataIndex: 1, seriesName: "факт" }, "ru")).toEqual({ row: 1, column: 2 });
    expect(pointAt(line, cs, rs, { dataIndex: 1, seriesName: "к прошлому периоду" }, "ru")).toBeNull();
    expect(pointAt({ type: "combo", x: "м", y: ["план"], lines: ["чек"] }, cs, rs, { dataIndex: 0, seriesName: "чек" }, "ru")).toEqual({ row: 0, column: 3 });
  });
  it("разные валюты отдельными графиками: строка своей валюты", () => {
    const cs = [c("м", "text"), c("валюта", "text", null, { unitKey: true }), c("сумма", "decimal")];
    const rs: Cell[][] = [["янв", "KZT", "1"], ["фев", "USD", "2"], ["фев", "KZT", "3"]];
    const ch: Chart = { type: "line", x: "м", y: ["сумма"], series: "валюта" };
    expect(pointAt(ch, cs, rs, { dataIndex: 1, seriesName: "KZT" }, "ru")).toEqual({ row: 2, column: 2 });
    expect(pointAt(ch, cs, rs, { dataIndex: 0, seriesName: "USD" }, "ru")).toBeNull();
  });
});

describe("ОШ-15: карта не складывает то, что нельзя складывать", () => {
  const rs: Cell[][] = [["Казахстан", "10", "KZT"], ["KZ", "5", "USD"], ["Germany", "2", "KZT"]];
  const mk = (y: Partial<ResultColumn>, u: Partial<ResultColumn>) => [c("страна", "text"), c("v", "decimal", null, y), c("cur", "text", null, u)];
  const map: Chart = { type: "map", place: "страна", y: ["v"] };
  it("разные валюты, среднее, координаты с разными валютами: отказ с причиной", () => {
    expect(buildView(map, mk({ additive: true }, { unitKey: true }), rs, LIGHT, "ru", ctx)).toMatchObject({ option: null, refuse: "map_units" });
    expect(buildView(map, mk({}, {}), rs, LIGHT, "ru", ctx)).toMatchObject({ option: null, refuse: "map_not_additive" });
    const geo = [c("lat", "decimal"), c("lon", "decimal"), c("v", "decimal"), c("cur", "text", null, { unitKey: true })];
    expect(buildView({ type: "map", lat: "lat", lon: "lon", y: ["v"] }, geo, [["51", "71", "1", "KZT"], ["43", "76", "2", "USD"]], LIGHT, "ru", ctx).refuse).toBe("map_units");
  });
  it("подразделение и сообщество единицами не считаются", () => {
    for (const name of ["business_unit", "community"]) expect(buildView(map, [c("страна", "text"), c("v", "decimal", null, { additive: true }), c(name, "text")], rs, LIGHT, "ru", ctx).option).not.toBeNull();
  });
  it("складываемое и по одной строке на страну рисуется", () => {
    expect(buildView(map, mk({ additive: true }, {}), rs, LIGHT, "ru", ctx).option).not.toBeNull();
    expect(buildView(map, mk({}, {}), [rs[0]!, rs[2]!], LIGHT, "ru", ctx).option).not.toBeNull();
  });
});

describe("ОШ-16: водопад ниже нуля", () => {
  const wc = [c("статья", "text"), c("сумма", "decimal", "₸")];
  const draw = (vals: number[]) => {
    const total = vals.reduce((a, v) => a + v, 0);
    const wf: Waterfall = { steps: vals.map((v, at) => ({ label: `s${at}`, value: String(v), at })), total: String(total), totalFrom: "computed", check: null, truncated: false, more: false };
    const o = buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, width: 1200, wf }).option!;
    return { series: o.series as S[], axis: o.yAxis as { min: number; max: number }, total };
  };
  /** Что закрашено на экране: ось складывает положительные и отрицательные части раздельно, первая часть прозрачная. */
  const painted = (series: S[], k: number): [number, number] => {
    let pos = 0, neg = 0; const out: number[] = [];
    series.forEach((s, i) => { const v = val(s.data[k]) ?? 0; const from = v >= 0 ? pos : neg; if (v >= 0) pos += v; else neg += v; if (i > 0 && v !== 0) out.push(from, from + v); });
    return [Math.min(...out), Math.max(...out)];
  };
  it.each([[[100, -150, 30]], [[-50, -20, 40]], [[-10, 30, -40, 5]], [[100, -20.5, 7]], [[50, -50, 10]]])("столбцы стоят между прежним и новым итогом: %j", (vals) => {
    const { series, axis, total } = draw(vals);
    let run = 0;
    vals.forEach((v, k) => {
      const [lo, hi] = painted(series, k);
      expect(lo).toBeCloseTo(Math.min(run, run + v), 9); expect(hi).toBeCloseTo(Math.max(run, run + v), 9);
      expect(axis.min).toBeLessThanOrEqual(lo); expect(axis.max).toBeGreaterThanOrEqual(hi);
      run += v;
    });
    const [lo, hi] = painted(series, vals.length);
    expect(lo).toBeCloseTo(Math.min(0, total), 9); expect(hi).toBeCloseTo(Math.max(0, total), 9);
  });
});

describe("ОШ-18: порядок и «Прочее» по всем строкам", () => {
  const cols = [c("филиал", "text"), c("сумма", "decimal", null, { additive: true })];
  const rows: Cell[][] = [["А", "1"], ["Б", "9"], ["В", "5"]];
  const top: Chart = { type: "bar", x: "филиал", y: ["сумма"], sort: "value_desc", limit: 1, other: true };
  beforeEach(() => { pages.length = 0; });
  it("все строки нужны порядку, пределу, кругу, карте и воронке", () => {
    expect(needsAllRows(top)).toBe(true);
    for (const type of ["pie", "map", "funnel"] as const) expect(needsAllRows({ type, y: [] })).toBe(true);
    expect(needsAllRows({ type: "line", y: [] })).toBe(false);
  });
  it("страницы собираются до конца и не больше предела", async () => {
    const { loadRows } = await import("./allRows");
    const all = await loadRows("p", "r", 10_000);
    expect(all.rows).toHaveLength(2500); expect(all.index[2499]).toBe(2499); expect(pages).toHaveLength(3);
    expect((await loadRows("p", "r", 1500)).rows).toHaveLength(1500);
    expect((await loadRows("p", "r", 60)).rows).toHaveLength(60);
  });
  it("часть строк: порядок запроса, «Прочее» нет, есть пометка; круг и карта не рисуются", () => {
    for (const partial of ["loaded", "truncated"] as const) {
      const v = buildView(top, cols, rows, LIGHT, "ru", { ...ctx, partial });
      expect(v.rows).toEqual([["А", "1"]]); expect(v.other).toBeNull(); expect(v.notes.map((n) => n.key)).toContain("partial_rows");
    }
    expect(buildView({ type: "pie", x: "филиал", y: ["сумма"] }, cols, rows, LIGHT, "ru", { ...ctx, partial: "loaded" })).toMatchObject({ option: null, refuse: "partial" });
    expect(buildView(top, cols, rows, LIGHT, "ru", ctx).other).toEqual({ value: "6", count: 2 });
  });
  it("в файле пропущенные строки названы", () => {
    const svg = chartSvg({ type: "line", x: "филиал", y: ["сумма"] }, cols, rows, "ru", undefined, { total: 5000 })!;
    expect(svg.replace(/&#160;|\u00a0|\u202f/g, " ")).toMatch(/Показано 3 из 5 ?000/);
  });
});

describe("ОШ-20: линия прошлого периода", () => {
  it("рисуется, хотя служба всегда пишет пояснение", async () => {
    const { addPrevious } = await import("../ui/ChartView");
    const cols = [c("м", "date"), c("n", "integer")], rows: Cell[][] = [["2026-01-01", 5], ["2026-02-01", 7]];
    const ch: Chart = { type: "line", x: "м", y: ["n"] };
    const view = buildView(ch, cols, rows, LIGHT, "ru", ctx);
    const cmp = { with: "previous", label: "к прошлому периоду", base: null, display: "", delta: null, deltaDisplay: null, percent: null, reason: "Пунктиром показан прошлый период", state: "clean", points: [{ x: "2026-01-01", y: "3" }, { x: "2026-02-01", y: "4" }] } as unknown as Comparison;
    addPrevious(view, ch, cmp, 0, "ru", "#777");
    expect((view.option!.series as S[]).map((s) => [s.name, s.data])).toEqual([["n", [5, 7]], ["к прошлому периоду", [3, 4]]]);
  });
});

describe("ОШ-22, ОШ-23: оформление", () => {
  it("смена вида на столбцы убирает границу, которую у столбцов служба не примет", () => {
    const cols = [c("м", "text"), c("n", "integer")];
    expect(switchType({ type: "line", x: "м", y: ["n"], look: { yMin: "50", yMax: "90" } }, "bar", cols).look).toEqual({ yMax: "90" });
  });
  it("«не горизонтально» действует и в файле", () => {
    const cols = [c("м", "text"), c("n", "integer")], rows: Cell[][] = [["а", 1], ["б", 2]];
    const flat = chartSvg({ type: "bar", x: "м", y: ["n"] }, cols, rows, "ru")!, up = chartSvg({ type: "bar", x: "м", y: ["n"], look: { horizontal: false } }, cols, rows, "ru")!;
    expect(up).not.toBe(flat); expect(up).toContain("<path");
  });
});

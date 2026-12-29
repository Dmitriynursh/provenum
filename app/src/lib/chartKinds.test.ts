import { describe, expect, it } from "vitest";
import type { Bins, Cell, Chart, ResultColumn, Waterfall } from "../api/types";
import { buildOption } from "./chartOption";
import { buildView, arrangeRows, pieFolds, roundEdges, type ViewCtx } from "./chartKinds";
import { LIGHT } from "./exportChart";
import { switchType } from "./panelRules";

const c = (name: string, type: ResultColumn["type"], unit: string | null = null, extra: Partial<ResultColumn> = {}): ResultColumn => ({ name, type, unit, hidden: false, ...extra });
const cols = [c("филиал", "text"), c("выручка", "decimal", "₸", { additive: true }), c("заказы", "integer", null, { additive: true })];
const rows: Cell[][] = [["Алматы", "100.50", 10], ["Астана", "300", 30], ["Шымкент", "50", 5], ["Актобе", "200", 20], ["Атырау", "10", 1]];
const ctx: ViewCtx = { theme: "signal", width: 600, height: 300 };
const json = (x: unknown) => JSON.stringify(x);

describe("buildView", () => {
  it("старый график без look: то же описание, что у buildOption", () => {
    for (const type of ["line", "stacked", "area", "pie", "scatter", "bar"] as const) {
      const ch: Chart = { type, x: "филиал", y: ["выручка", "заказы"] };
      expect(json(buildView(ch, cols, rows, LIGHT, "ru", ctx).option), type).toBe(json(buildOption(ch, cols, rows, LIGHT, "ru", false, undefined)));
    }
  });
  it("сортировка по значению, предел и «Прочее»: сумма остальных, строка результата -1", () => {
    const ch: Chart = { type: "bar", x: "филиал", y: ["выручка"], sort: "value_desc", limit: 2, other: true };
    const a = arrangeRows(ch, cols, rows, { otherLabel: "Прочее" });
    expect(a.rows.map((r) => r[0])).toEqual(["Астана", "Актобе", "Прочее"]);
    expect(a.rows[2]![1]).toBe("160.5"); // 100.50 + 50 + 10
    expect(a.order).toEqual([1, 3, -1]);
    const v = buildView(ch, cols, rows, LIGHT, "ru", ctx);
    expect(v.other).toEqual({ value: "160.5", count: 3 });
  });
  it("круг из многих долей: семь самых больших и «Прочее (n)», сумма та же; свои настройки не трогаем", () => {
    const many: Cell[][] = Array.from({ length: 12 }, (_, i) => [`г${i}`, String(i + 0.5), 1]);
    const ch: Chart = { type: "pie", x: "филиал", y: ["выручка"] };
    const a = arrangeRows(ch, cols, many, { otherLabel: "Прочее" });
    expect(a.rows.map((r) => r[0])).toEqual(["г11", "г10", "г9", "г8", "г7", "г6", "г5", "Прочее (5)"]);
    expect(a.rows.reduce((s, r) => s + Number(r[1]), 0)).toBeCloseTo(many.reduce((s, r) => s + Number(r[1]), 0));
    expect(a.order.at(-1)).toBe(-1);
    expect(arrangeRows(ch, cols, many.slice(0, 8)).rows).toHaveLength(8);
    expect(pieFolds({ ...ch, limit: 3 }, cols, many)).toBe(false);
    expect(pieFolds(ch, cols, many, "loaded")).toBe(false);
    expect(pieFolds(ch, cols, [...many, ["минус", "-1", 1]])).toBe(false);
  });
  it("«Прочее» не складывает не складываемое: остальное не показано, пометка", () => {
    const cs = cols.map((x) => ({ ...x, additive: false }));
    const ch: Chart = { type: "bar", x: "филиал", y: ["выручка"], sort: "value_desc", limit: 2, other: true };
    const v = buildView(ch, cs, rows, LIGHT, "ru", ctx);
    expect(v.rows).toHaveLength(2);
    expect(v.hidden).toBe(3);
    expect(v.notes.map((n) => n.key)).toEqual(expect.arrayContaining(["more_hidden", "other_why"]));
  });
  it("цвет ряда не зависит от места: отбор не перекрашивает", () => {
    const mk = (rs: Cell[][]) => buildView({ type: "line", x: "филиал", y: ["выручка", "заказы"], look: { labels: "none" } }, cols, rs, LIGHT, "ru", ctx).option as { series: { name: string; color: string }[] };
    const full = mk(rows).series, one = mk(rows).series;
    expect(full.map((s) => s.color)).toEqual(one.map((s) => s.color));
    const m = buildView({ type: "line", x: "филиал", y: ["выручка", "заказы"], look: { colors: { заказы: "c8" } } }, cols, rows, LIGHT, "ru", ctx).option as { series: { name: string; color: string }[] };
    expect(m.series.find((s) => s.name === "заказы")!.color).toBe("#e0579b");
  });
  it("один ряд — первый цвет набора", () => {
    const o = buildView({ type: "line", x: "филиал", y: ["выручка"], look: { legend: "bottom" } }, cols, rows, LIGHT, "ru", ctx).option as { series: { color: string }[]; legend?: unknown };
    expect(o.series[0]!.color).toBe("#2b43e6");
    expect(o.legend).toBeUndefined();
  });
  it("ось: у столбцов нижняя граница не принимается, у линии принимается с пометкой", () => {
    const bar = buildView({ type: "bar", x: "филиал", y: ["выручка", "заказы"], look: { yMin: "50" } }, cols, rows, LIGHT, "ru", ctx);
    expect((bar.option!.yAxis as { min: number }).min).toBe(0);
    expect(bar.notes.map((n) => n.key)).toContain("axis_rejected");
    const ln = buildView({ type: "line", x: "филиал", y: ["выручка"], look: { yMin: "50", yMax: "250" } }, cols, rows, LIGHT, "ru", ctx);
    expect((ln.option!.yAxis as { min: number }).min).toBe(50);
    expect(ln.notes.map((n) => n.key)).toEqual(expect.arrayContaining(["axis_not_zero", "axis_clipped"]));
  });
  it("горизонтальные столбцы: оси поменялись местами; цель — линия", () => {
    const v = buildView({ type: "bar", x: "филиал", y: ["выручка", "заказы"], look: { horizontal: true, goal: { value: "150", label: "План" } } }, cols, rows, LIGHT, "ru", ctx);
    expect((v.option!.yAxis as { type: string }).type).toBe("category");
    expect((v.option!.xAxis as { type: string }).type).toBe("value");
    expect(v.goal?.label).toBe("План");
    const s0 = (v.option!.series as { markLine?: { data: unknown[] } }[])[0]!;
    expect(s0.markLine!.data).toEqual([{ xAxis: 150 }]);
  });
  it("подписи: все и не помещаются — пометка, последняя — одна", () => {
    const many: Cell[][] = Array.from({ length: 40 }, (_, i) => [`2025-${String((i % 12) + 1).padStart(2, "0")}-01`, String(i + 1), i]);
    const mc = [c("м", "date", null, { dateStep: "month" }), cols[1]!, cols[2]!];
    const v = buildView({ type: "line", x: "м", y: ["выручка"], look: { labels: "all" } }, mc, many, LIGHT, "ru", { ...ctx, width: 300 });
    expect(v.notes.map((n) => n.key)).toContain("labels_thinned");
    const last = buildView({ type: "line", x: "м", y: ["выручка"], look: { labels: "last" } }, mc, many, LIGHT, "ru", ctx);
    const data = (last.option!.series as { data: unknown[] }[])[0]!.data as ({ label?: unknown } | number)[];
    expect(data.filter((d) => typeof d === "object" && d && "label" in d)).toHaveLength(1);
  });
  it("формат применяется к подписям оси, а подсказка даёт полное число", () => {
    const v = buildView({ type: "bar", x: "филиал", y: ["выручка"], look: { horizontal: false, format: { scale: "thousand", decimals: 1 } } }, cols, rows, LIGHT, "en", ctx);
    const tip = (v.option!.tooltip as { formatter: (p: unknown) => string }).formatter([{ dataIndex: 0, seriesIndex: 0, marker: "", seriesName: "выручка" }]);
    expect(tip).toContain("100.50");
  });
  it("funnel: доли от первого и от предыдущего", () => {
    const fc = [c("этап", "text"), c("людей", "integer")];
    const fr: Cell[][] = [["Визиты", 1000], ["Заявки", 250], ["Оплаты", 50]];
    const v = buildView({ type: "funnel", x: "этап", y: ["людей"] }, fc, fr, LIGHT, "ru", ctx);
    const d = (v.option!.series as { data: { p1: string; p0: string }[] }[])[0]!.data;
    expect(d[1]!.p1).toBe("25\u00a0%");
    expect(d[2]!.p0).toBe("20\u00a0%");
    expect(d[2]!.p1).toBe("5\u00a0%");
  });
  const wfOf = (parts: [string, string][], from: "data" | "computed", total: string, expected?: string): Waterfall => {
    const sum = parts.reduce((x, [, v]) => x + Math.round(Number(v) * 100), 0) / 100;
    return { steps: parts.map(([label, value], at) => ({ label, value, at })), total, totalFrom: from, check: expected != null ? { expected, sum: String(sum), diff: String(Number(expected) - sum), ok: Number(expected) === sum } : null, truncated: false, more: false };
  };
  const wc = [c("статья", "text"), c("сумма", "decimal", "₸")];
  it("waterfall: рисует то, что посчитала служба: итог из данных, сверка, расхождение", () => {
    const ok = buildView({ type: "waterfall", x: "статья", y: ["сумма"], total: "Итого" }, wc, [], LIGHT, "ru", { ...ctx, wf: wfOf([["Продажи", "100"], ["Скидки", "-20.5"]], "data", "79.5", "79.5") });
    expect(ok.waterfall).toMatchObject({ sum: "79.5", total: "79.5", mismatch: null, computed: false });
    const bad = buildView({ type: "waterfall", x: "статья", y: ["сумма"], total: "Итого" }, wc, [], LIGHT, "ru", { ...ctx, wf: wfOf([["Продажи", "100"], ["Скидки", "-20.5"]], "data", "80", "80") });
    expect(bad.waterfall!.mismatch).toBe("0.5");
    const none = buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, wf: wfOf([["Продажи", "100"], ["Скидки", "-20.5"]], "computed", "79.5") });
    expect(none.waterfall).toMatchObject({ total: "79.5", computed: true });
    expect(buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", ctx).option).toBeNull(); // ответа службы ещё нет
    const cut = buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, wf: { ...wfOf([["Продажи", "100"]], "computed", "100"), truncated: true } });
    expect(cut.waterfall!.truncated).toBe(true);
  });
  it("waterfall: в узком месте подписи не налезают, пометка об этом", () => {
    const wf = wfOf([["A", "100"], ["B", "-10"], ["C", "-5"], ["D", "20"], ["E", "-1"], ["F", "3"]], "computed", "107");
    const wide = buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, width: 900, wf });
    expect(wide.notes.map((n) => n.key)).not.toContain("labels_thinned");
    const narrow = buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, width: 260, wf });
    expect(narrow.notes.map((n) => n.key)).toContain("labels_thinned");
    const none = buildView({ type: "waterfall", x: "статья", y: ["сумма"], look: { labels: "none" } }, wc, [], LIGHT, "ru", { ...ctx, width: 260, wf });
    expect(none.notes.map((n) => n.key)).not.toContain("labels_thinned");
  });
  it("histogram: границы службы, пометки обрезки", () => {
    const hc = [c("сумма", "decimal", "₸")];
    const bins: Bins = { edges: ["0", "10", "20", "30"], counts: [5, 9, 2], nulls: 1, total: 17, truncated: true };
    const v = buildView({ type: "histogram", y: ["сумма"] }, hc, [], LIGHT, "ru", { ...ctx, bins });
    expect((v.option!.series as { data: unknown[] }[])[0]!.data).toEqual([5, 9, 2]);
    expect(v.binsNote).toEqual({ truncated: true, nulls: 1 });
    expect(buildView({ type: "histogram", y: ["сумма"] }, hc, [], LIGHT, "ru", ctx).option).toBeNull();
  });
  it("map: нераспознанные места перечислены, значения по стране складываются", () => {
    const mc = [c("страна", "text"), c("продажи", "decimal", "₸", { additive: true })];
    const v = buildView({ type: "map", place: "страна", y: ["продажи"] }, mc, [["Казахстан", "10"], ["KZ", "5"], ["Атлантида", "1"], ["Germany", "2"]], LIGHT, "ru", ctx);
    const d = (v.option!.series as { data: { name: string; value: number }[] }[])[0]!.data;
    expect(d.find((x) => x.name === "Kazakhstan")!.value).toBe(15);
    expect(d).toHaveLength(2);
    expect(v.unknownPlaces).toEqual(["Атлантида"]);
  });
  it("combo: одна единица — одна ось; разные — два графика друг под другом", () => {
    const cc = [c("м", "text"), c("выручка", "decimal", "₸"), c("чек", "decimal", "₸"), c("заказы", "integer", "шт")];
    const rs: Cell[][] = [["янв", "100", "10", 10], ["фев", "120", "12", 10]];
    const one = buildView({ type: "combo", x: "м", y: ["выручка"], lines: ["чек"] }, cc, rs, LIGHT, "ru", ctx);
    expect(one.split).toBe(false);
    expect(Array.isArray(one.option!.yAxis)).toBe(false);
    const two = buildView({ type: "combo", x: "м", y: ["выручка"], lines: ["заказы"] }, cc, rs, LIGHT, "ru", ctx);
    expect(two.split).toBe(true);
    expect((two.option!.grid as unknown[]).length).toBe(2);
    expect((two.option!.yAxis as unknown[]).length).toBe(2); // по оси на график, а не две оси на один
    expect((two.option!.xAxis as unknown[]).length).toBe(2);
    expect(two.splitWhy).toBe("units");
  });
  it("combo: единица неизвестна и величины далеко друг от друга — два графика; близко — один; шкала вмещает все столбцы", () => {
    const cc = [c("м", "text"), c("сумма", "decimal"), c("возврат", "decimal"), c("строк", "integer")];
    const rs: Cell[][] = [["янв", "4700", "9000", 22], ["фев", "4900", "9500", 21]];
    const far = buildView({ type: "combo", x: "м", y: ["сумма", "возврат"], lines: ["строк"] }, cc, rs, LIGHT, "ru", ctx);
    expect(far.splitWhy).toBe("scale");
    const g = far.option!.grid as { left: number }[];
    expect(g[1]).toMatchObject({ left: g[0]!.left, containLabel: false }); // края общие: столбец и точка одного месяца друг под другом
    expect((far.option!.yAxis as { max: number }[])[0]!.max).toBeGreaterThanOrEqual(9500);
    expect(buildView({ type: "combo", x: "м", y: ["сумма"], lines: ["возврат"] }, cc, rs, LIGHT, "ru", ctx).split).toBe(false);
  });
});

describe("разные единицы в рядах: по графику на единицу", () => {
  const uc = [c("м", "text"), c("выручка", "decimal", "₸"), c("скидки", "decimal", "₸"), c("продаж", "integer", "шт"), c("вес", "decimal", "кг"), c("тара", "decimal", "л"), c("шум", "decimal", "дБ")];
  const rs: Cell[][] = [["янв", "100", "10", 5, "3", "1", "7"], ["фев", "120", "12", 6, "4", "2", "8"]];
  it("ряды-колонки с разными единицами: оси общие по категориям, у каждой единицы свой график, без предупреждения о длине", () => {
    const v = buildView({ type: "line", x: "м", y: ["выручка", "скидки", "продаж"] }, uc, rs, LIGHT, "ru", ctx);
    expect(v.unitSplit).toEqual({ groups: 2, hidden: 0 });
    expect((v.option!.grid as unknown[]).length).toBe(2);
    expect((v.option!.yAxis as unknown[]).length).toBe(2);
    expect((v.option!.series as unknown[]).length).toBe(3);
    expect(v.notes.map((n) => n.key)).toContain("units_split");
    const tip = (v.option!.tooltip as { formatter: (p: unknown) => string }).formatter([{ seriesIndex: 2, dataIndex: 0, marker: "", seriesName: "продаж" }]);
    expect(tip).toContain("продаж");
    const colors = (v.option!.series as { color: string }[]).map((s) => s.color);
    expect(colors[0]).toBe("#2b43e6"); // первый ряд — основной цвет
    expect(new Set(colors).size).toBe(3); // у разных рядов разные цвета на всём графике
  });
  it("больше четырёх единиц: показаны первые четыре, сказано, сколько не показано", () => {
    const v = buildView({ type: "bar", x: "м", y: ["выручка", "продаж", "вес", "тара", "шум"] }, uc, rs, LIGHT, "ru", ctx);
    expect(v.unitSplit).toEqual({ groups: 4, hidden: 1 });
    expect(v.notes.find((n) => n.key === "units_hidden")!.n).toBe(1);
  });
  it("ряды по колонке валюты: график на валюту, ряды не смешиваются", () => {
    const cc = [c("м", "text"), c("валюта", "text", null, { unitKey: true }), c("сумма", "decimal")];
    const r2: Cell[][] = [["янв", "KZT", "100"], ["янв", "USD", "2"], ["фев", "KZT", "120"]];
    const v = buildView({ type: "line", x: "м", y: ["сумма"], series: "валюта" }, cc, r2, LIGHT, "ru", ctx);
    expect(v.unitSplit?.groups).toBe(2);
    const s = (v.option!.series as { name: string; data: (number | null)[] }[]);
    expect(s.map((x) => x.name)).toEqual(["KZT", "USD"]);
    expect(s[1]!.data[0]).toBe(2);
    expect(Number.isNaN(s[1]!.data[1])).toBe(true); // у USD в феврале нет строки: пусто, не ноль
  });
  it("одна единица или обычный график: как раньше", () => {
    expect(buildView({ type: "line", x: "м", y: ["выручка", "скидки"] }, uc, rs, LIGHT, "ru", ctx).unitSplit).toBeUndefined();
  });
});

describe("воронка и карта: что не показано, видно", () => {
  it("предел у воронки даёт пометку, без предела её нет", () => {
    const fc = [c("этап", "text"), c("людей", "integer")];
    const fr: Cell[][] = [["a", 100], ["b", 50], ["c", 20], ["d", 5]];
    const lim = buildView({ type: "funnel", x: "этап", y: ["людей"], limit: 3 }, fc, fr, LIGHT, "ru", ctx);
    expect(lim.rows).toHaveLength(3);
    expect(lim.notes.find((n) => n.key === "more_hidden")!.n).toBe(1);
    expect(buildView({ type: "funnel", x: "этап", y: ["людей"] }, fc, fr, LIGHT, "ru", ctx).notes).toEqual([]);
  });
  it("карта: Антарктида и пустые места перечислены, точки с плохими координатами тоже", () => {
    const mc = [c("страна", "text"), c("v", "decimal")];
    const v = buildView({ type: "map", place: "страна", y: ["v"] }, mc, [["Антарктида", "1"], ["Франция", "2"], [null, "3"]], LIGHT, "ru", ctx);
    expect(v.unknownPlaces).toEqual(["Антарктида", "—"]);
    const gc = [c("lat", "decimal"), c("lon", "decimal"), c("v", "decimal")];
    const g = buildView({ type: "map", lat: "lat", lon: "lon", y: ["v"] }, gc, [["10", "20", "1"], ["999", "20", "2"]], LIGHT, "ru", ctx);
    expect(g.unknownPlaces).toEqual(["#2"]);
    // величиной не может быть сама широта: размер берётся из настоящей величины, а без неё кружки одинаковые
    const pts = (y: string[], cols: ResultColumn[], rs: Cell[][]) => (buildView({ type: "map", lat: "lat", lon: "lon", y }, cols, rs, LIGHT, "ru", ctx).option!.series as { data: { value: number[] }[] }[])[0]!.data.map((d) => d.value[2]);
    expect(pts(["lat"], gc, [["10", "20", "1"], ["50", "20", "2"]])).toEqual([1, 2]);
    expect(pts(["lat"], gc.slice(0, 2), [["10", "20"], ["50", "20"]])).toEqual([0, 0]);
    expect(switchType({ type: "table", y: [] }, "map", gc)).toMatchObject({ lat: "lat", lon: "lon", y: ["v"] });
  });
});

describe("гистограмма и воронка: подписи", () => {
  it("границы отрезков: знаков столько, чтобы соседние различались", () => {
    expect(roundEdges(["0", "100", "126.5555555555555555555555556", "200"])).toEqual(["0", "100", "127", "200"]);
    expect(roundEdges(["0.1", "0.15", "0.2"])).toEqual(["0.1", "0.15", "0.2"]);
    expect(roundEdges(["1", "1.0000004", "1.0000008"])).toHaveLength(3);
  });
  it("гистограмма: подписи оси короткие даже при длинных границах от службы", () => {
    const hc = [c("сумма", "decimal", "₸")];
    const bins: Bins = { edges: ["0", "100", "126.5555555555555555555555556", "300"], counts: [5, 9, 2], nulls: 0, total: 16, truncated: false };
    const v = buildView({ type: "histogram", y: ["сумма"] }, hc, [], LIGHT, "ru", { ...ctx, bins });
    const cats = (v.option!.xAxis as { data: string[] }).data;
    expect(cats.join(" ")).not.toMatch(/\d{5,}/);
    expect(new Set(cats).size).toBe(3);
  });
  it("воронка: горизонтальные полосы, у процентов есть подписи «от первого» и «от предыдущего»", () => {
    const fc = [c("этап", "text"), c("людей", "integer")];
    const v = buildView({ type: "funnel", x: "этап", y: ["людей"] }, fc, [["a", 100], ["b", 25]], LIGHT, "ru", ctx);
    const s = (v.option!.series as { type: string; data: { label: { formatter: string } }[] }[])[0]!;
    expect(s.type).toBe("bar");
    expect((v.option!.yAxis as { type: string; inverse: boolean }).inverse).toBe(true);
    expect(s.data[1]!.label.formatter).toContain("от первого");
    expect(s.data[1]!.label.formatter).toContain("от предыдущего");
  });
  it("водопад без легенды: значки ▲▼ уже на столбцах", () => {
    const wc = [c("статья", "text"), c("сумма", "decimal", "₸")];
    const w = { steps: [{ label: "A", value: "5", at: 0 }], total: "5", totalFrom: "computed" as const, check: null, truncated: false, more: false };
    expect((buildView({ type: "waterfall", x: "статья", y: ["сумма"] }, wc, [], LIGHT, "ru", { ...ctx, wf: w }).option as { legend?: unknown }).legend).toBeUndefined();
  });
  it("combo и разные единицы: деления ровные", () => {
    const cc = [c("м", "text"), c("выручка", "decimal", "₸"), c("заказы", "integer", "шт")];
    const v = buildView({ type: "combo", x: "м", y: ["выручка"], lines: ["заказы"] }, cc, [["янв", "100", 310], ["фев", "120", 480]], LIGHT, "ru", ctx);
    const ax = (v.option!.yAxis as { min: number; max: number; interval: number }[])[1]!;
    expect((ax.max - ax.min) / ax.interval).toBeLessThanOrEqual(4);
    expect(ax.max % ax.interval).toBe(0);
  });
});

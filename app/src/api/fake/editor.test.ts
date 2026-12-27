import { beforeAll, describe, expect, it } from "vitest";
import type { Bins, Dashboard, FilterColumn, FilterValues, Pivot, RowsBehind } from "../types";
import { FakeCore } from "./index";
import { addDays, addMonths, previousPeriod, seedEditor } from "./editor";

const core = new FakeCore(() => {});
const path = [...core.projects.keys()][0]!;
const h = async <T,>(m: string, p: object = {}) => structuredClone(await core.handle(m as never, { project: path, ...p } as never)) as T;
const tile = (d: Dashboard, id: string) => d.tiles.find((t) => t.id === id)!;
const num = (d: Dashboard, id: string) => Number(tile(d, id).preview[0]![0]);

const NOV = { name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } };
beforeAll(async () => {
  seedEditor(core.projects.get(path)!);
  const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
  expect((d.params[0]!.value as { preset: string }).preset).toBe("this_year"); // дашборд открывается с «с начала года»
  await h("dashboard.save", { dashboard: "ded", params: [NOV], tiles: d.tiles });
});

describe("поддельная служба 0.4.0", () => {
  it("дашборд виден, плитки посчитаны, у текстовых нет расчёта", async () => {
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    expect(d.tiles.length).toBeGreaterThan(10);
    expect(tile(d, "k1").result?.rows).toBe(1);
    expect(tile(d, "h1").result).toBeNull();
    expect(tile(d, "x1").kind).toBe("text");
    expect(tile(d, "b1").chart.look?.labels).toBe("all"); // вид плитки уже итоговый
    expect(tile(d, "m1").chart.type).toBe("line");
  });
  it("фильтр действительно меняет числа и помечает плитки, где не действует", async () => {
    const before = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const cols = await h<{ columns: FilterColumn[] }>("filter.columns", { dashboard: "ded" });
    expect(cols.columns.map((c) => c.label)).toContain("Филиал");
    const vals = await h<FilterValues>("filter.values", { target: cols.columns[0]!.targets[0]! });
    expect(vals.values[0]!.count).toBeGreaterThan(0);
    const one = await h<FilterValues>("filter.values", { target: cols.columns[0]!.targets[0]!, search: "алм" });
    expect(one.values.map((v) => v.value)).toEqual(["Алматы"]);
    await h("dashboard.save", { dashboard: "ded", filters: [{ id: "f1", label: "Филиал", targets: cols.columns[0]!.targets, values: ["Алматы"] }], tiles: before.tiles });
    const after = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    expect(num(after, "k1")).toBeLessThan(num(before, "k1"));
    expect(tile(after, "k1").filters).toEqual([{ id: "f1", applied: true }]);
    expect(tile(after, "f1").filters![0]!.applied).toBe(false);
    expect(tile(after, "f1").filters![0]!.reason).toMatch(/crm\.leads/);
    // по филиалам остался один
    expect(tile(after, "b1").result!.rows).toBe(1);
    // пустой список значений — фильтр не действует
    await h("dashboard.save", { dashboard: "ded", filters: [{ id: "f1", label: "Филиал", targets: cols.columns[0]!.targets, values: [] }], tiles: after.tiles });
    expect(num(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "k1")).toBe(num(before, "k1"));
  });
  it("отбор щелчком: другие плитки меняются, своя нет; нельзя вывести — cannot_pick", async () => {
    const base = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const live = await h<Dashboard>("dashboard.get", { dashboard: "ded", live: { picks: [{ tile: "b1", column: "филиал", value: "Астана" }] } });
    expect(num(live, "k1")).toBeLessThan(num(base, "k1"));
    expect(tile(live, "b1").result!.rows).toBe(tile(base, "b1").result!.rows);
    expect(tile(live, "k1").filters).toEqual([{ id: "pick", applied: true }]);
    // выбранное не записано в файл
    expect(num(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "k1")).toBe(num(base, "k1"));
    await expect(h("dashboard.get", { dashboard: "ded", live: { picks: [{ tile: "k3", column: "чек", value: "1" }] } })).rejects.toMatchObject({ code: "cannot_pick" });
  });
  it("отбор по месяцу делает период; провал по дате меняет шаг", async () => {
    const base = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const live = await h<Dashboard>("dashboard.get", { dashboard: "ded", live: { picks: [{ tile: "m1", column: "месяц", value: "2026-11-01" }] } });
    expect(num(live, "k1")).toBe(num(base, "k1")); // ноябрь = текущий период
    const live2 = await h<Dashboard>("dashboard.get", { dashboard: "ded", live: { picks: [{ tile: "m1", column: "месяц", value: "2026-10-01" }] } });
    expect(num(live2, "k1")).not.toBe(num(base, "k1"));
    const drilled = await h<Dashboard>("dashboard.get", { dashboard: "ded", live: { drill: { m1: { grain: "day", start: "2026-11-01", end: "2026-12-01" } } } });
    expect(tile(drilled, "m1").result!.rows).toBeGreaterThan(26);
    expect(tile(drilled, "m1").result!.columns[0]!.dateStep).toBe("day");
    expect(tile(drilled, "m1").drill).toEqual({ grain: "day", start: "2026-11-01", end: "2026-12-01" });
  });
  it("сравнение: прошлый период, год, план, причина", async () => {
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const c = tile(d, "k1").comparison!;
    expect(c.with).toBe("year");
    expect(c.period).toEqual({ start: "2025-11-01", end: "2025-12-01" });
    expect(c.partialDays).toBeUndefined();
    expect(c.percent).not.toBeNull();
    expect(tile(d, "k2").comparison!.with).toBe("previous");
    expect(tile(d, "k3").comparison).toMatchObject({ with: "plan", base: "52000" });
    // линия: значения прошлого периода по местам нынешнего
    await h("dashboard.save", { dashboard: "ded", tiles: d.tiles.map((t) => (t.id === "m1" ? { ...t, compare: { with: "previous" } } : t)) });
    const d2 = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    expect(tile(d2, "m1").comparison!.points).toHaveLength(1);
    // с начала года: период до 27 декабря, данные по 30 ноября, поэтому сравнение за столько же дней от начала
    await h("dashboard.save", { dashboard: "ded", params: [{ name: "period", type: "date_range", value: { start: "2026-01-01", end: "2026-12-28", preset: "this_year" } }], tiles: d2.tiles });
    const yr = tile(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "k1").comparison!;
    expect(yr.partialDays).toBe(334);
    expect(yr.period).toEqual({ start: "2025-01-01", end: "2025-12-01" });
    await h("dashboard.save", { dashboard: "ded", params: [NOV], tiles: d2.tiles });
    // период выходит за «данные по»: за столько же дней, сказано
    await h("dashboard.save", { dashboard: "ded", params: [{ name: "period", type: "date_range", value: { start: "2026-12-01", end: "2026-12-28", preset: "this_month" } }], tiles: d2.tiles });
    const p = tile(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "k1");
    expect(p.comparison!.partialDays ?? 0).toBeGreaterThanOrEqual(0);
    expect(p.comparison!.reason ?? p.comparison!.base).toBeTruthy();
  });
  it("прошлый период: месяцы по месяцам, иначе по дням", () => {
    expect(previousPeriod({ start: "2026-11-01", end: "2026-12-01" })).toEqual({ start: "2026-10-01", end: "2026-11-01" });
    expect(previousPeriod({ start: "2026-10-01", end: "2027-01-01" })).toEqual({ start: "2026-07-01", end: "2026-10-01" });
    expect(previousPeriod({ start: "2026-11-05", end: "2026-11-15" })).toEqual({ start: "2026-10-26", end: "2026-11-05" });
    expect(addMonths("2026-01-31", 1)).toBe("2026-03-03");
    expect(addDays("2026-02-28", 1)).toBe("2026-03-01");
  });
  it("быстрые периоды по поясу проекта; «Обновить» пересчитывает даты", async () => {
    const r = await h<{ presets: { id: string; start: string; end: string }[]; today: string }>("period.presets");
    expect(r.presets).toHaveLength(11);
    expect(r.presets.find((x) => x.id === "prev_month")).toMatchObject({ start: "2026-11-01", end: "2026-12-01" });
    expect(r.presets.find((x) => x.id === "this_month")!.end).toBe(addDays(r.today, 1));
    await h("dashboard.save", { dashboard: "ded", params: [{ name: "period", type: "date_range", value: { start: "2026-01-01", end: "2026-02-01", preset: "last_7" } }], tiles: (await h<Dashboard>("dashboard.get", { dashboard: "ded" })).tiles });
    await h("dashboard.refresh", { dashboard: "ded" });
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    expect((d.params[0]!.value as { start: string }).start).toBe(addDays(r.today, -6));
  });
  it("«Показать строки»: сумма строк сходится с числом; среднее не сверяется; сложное отказывает", async () => {
    await h("dashboard.save", { dashboard: "ded", params: [{ name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } }], tiles: (await h<Dashboard>("dashboard.get", { dashboard: "ded" })).tiles });
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const b = tile(d, "b1");
    const rows = await h<RowsBehind>("result.rows", { ref: b.result!.ref, column: "выручка", row: 0 });
    expect(rows.check).toMatchObject({ kind: "sum", ok: true });
    expect(rows.total).toBeGreaterThan(0);
    const cnt = await h<RowsBehind>("result.rows", { ref: b.result!.ref, column: "продаж", row: 0 });
    expect(cnt.check).toMatchObject({ kind: "count", ok: true });
    const avg = await h<RowsBehind>("result.rows", { ref: tile(d, "p1").result!.ref, column: "чек", row: 0 });
    expect(avg.check).toBeNull();
    expect(avg.checkNote).toBeTruthy();
    await expect(h("result.rows", { ref: tile(d, "w1").result!.ref, column: "сумма", row: 0 })).rejects.toMatchObject({ code: "cannot_open_rows" });
  });
  it("сводная: итоги только у складываемого; гистограмма: границы по всем строкам", async () => {
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const pv = await h<Pivot>("result.pivot", { ref: tile(d, "v1").result!.ref, rows: ["товар"], cols: ["филиал"], value: "выручка" });
    expect(pv.totals).not.toBeNull();
    expect(pv.totals!.grand).toBe((pv.totals!.rows as string[]).reduce((a, x) => (Number(a) + Number(x)).toFixed(2), "0"));
    const avg = await h<Pivot>("result.pivot", { ref: tile(d, "p1").result!.ref, rows: ["товар"], cols: [], value: "чек" });
    expect(avg.totals).toBeNull();
    expect(avg.totalsReason).toBeTruthy();
    const bins = await h<Bins>("result.bins", { ref: tile(d, "g1").result!.ref, column: "сумма", bins: 10 });
    expect(bins.counts.reduce((a, x) => a + x, 0) + bins.nulls).toBe(bins.total);
    expect(bins.edges.length).toBe(bins.counts.length + 1);
  });
  it("водопад сходится, паспорт числа называет фильтры", async () => {
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const w = tile(d, "w1");
    const rs = await h<{ rows: string[][] }>("result.page", { ref: w.result!.ref, offset: 0, limit: 10 });
    const [g, s, r, n] = rs.rows.map((x) => Math.round(Number(x[1]) * 100));
    expect(g! + s! + r!).toBe(n);
    const wf = await h<import("../types").Waterfall>("result.waterfall", { ref: w.result!.ref, x: "статья", value: "сумма", total: "Чистая" });
    expect(wf.steps.map((q) => q.label)).toEqual(["Валовая", "Скидки", "Возвраты"]);
    expect(wf.totalFrom).toBe("data");
    expect(wf.check).toMatchObject({ ok: true, diff: "0.00" });
    const noTot = await h<import("../types").Waterfall>("result.waterfall", { ref: w.result!.ref, x: "статья", value: "сумма" });
    expect(noTot.totalFrom).toBe("computed");
    const ps = await h<{ filters: string[]; value: string }>("result.passport", { ref: tile(d, "k1").result!.ref, column: "выручка", row: 0 });
    expect(ps.filters[0]).toBeTruthy();
  });
  it("сохранение плитки: свой вид, «как в анализе», текст", async () => {
    const d = await h<Dashboard>("dashboard.get", { dashboard: "ded" });
    const tiles = d.tiles.map((t) => (t.id === "m1" ? { ...t, view: { type: "bar" as const, x: "месяц", y: ["выручка"], look: { labels: "last" as const } } } : t));
    await h("dashboard.save", { dashboard: "ded", tiles });
    expect(tile(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "m1").chart.type).toBe("bar");
    await h("dashboard.save", { dashboard: "ded", tiles: tiles.map((t) => (t.id === "m1" ? { ...t, view: null } : t)) });
    expect(tile(await h<Dashboard>("dashboard.get", { dashboard: "ded" }), "m1").chart.type).toBe("line");
    await expect(h("dashboard.save", { dashboard: "ded", tiles: [...tiles, { id: "bad", kind: "title", text: " ", title: "x", stepId: "", analysisId: "", at: { x: 0, y: 0, w: 1, h: 1 }, params: {}, ignores: [] }] })).rejects.toBeTruthy();
  });
});

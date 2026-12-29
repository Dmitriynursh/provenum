import { describe, expect, it } from "vitest";
import type { Chart, ResultColumn } from "../api/types";
import { buildOption } from "./chartOption";
import { LIGHT } from "./exportChart";
import { buildView, markRunning, pointAt } from "./chartKinds";
import { incompleteNote, incompleteSegments, stepByDates } from "./incomplete";
import { named, namer } from "./names";
import { setLang } from "../i18n";

const cols: ResultColumn[] = [{ name: "m", type: "date", unit: null, hidden: false }, { name: "a_sum", type: "decimal", unit: null, hidden: false }, { name: "b_sum", type: "decimal", unit: null, hidden: false }];
const rows = [["2026-10-01", "5", "6"], ["2026-11-01", "7", "8"], ["2026-12-01", "2", "3"]];

describe("подписи колонок", () => {
  it("меняют показанное, а щелчок по-прежнему попадает в настоящую колонку", () => {
    const chart: Chart = { type: "line", x: "m", y: ["a_sum", "b_sum"], look: { names: { a_sum: "Факт", b_sum: "План" }, colors: { b_sum: "c3" }, rules: [{ column: "a_sum", op: "gt", value: "1", tone: "good" }] } };
    const n = named(chart, cols);
    expect(n.chart.y).toEqual(["Факт", "План"]);
    expect(n.chart.look).toEqual({ colors: { План: "c3" }, rules: [{ column: "Факт", op: "gt", value: "1", tone: "good" }] });
    const o = buildOption(n.chart, n.columns, rows, LIGHT, "ru") as { series: { name: string }[] };
    expect(o.series.map((s) => s.name)).toEqual(["Факт", "План"]);
    expect(pointAt(n.chart, n.columns, rows, { dataIndex: 1, seriesName: "План" }, "ru")).toEqual({ row: 1, column: 2 });
    expect(chart.y).toEqual(["a_sum", "b_sum"]);
  });
  it("одинаковые подписи и подпись, равная чужому имени, не берутся", () => {
    expect(named({ type: "line", x: "m", y: ["a_sum", "b_sum"], look: { names: { a_sum: "Сумма", b_sum: "Сумма" } } }, cols).chart.y).toEqual(["a_sum", "b_sum"]);
    expect(namer({ type: "table", y: [], look: { names: { a_sum: "b_sum" } } }, cols)("a_sum")).toBe("a_sum");
  });
});

describe("период ещё идёт", () => {
  it("шаг виден по самим датам, без него и для дней ничего не помечаем", () => {
    expect(stepByDates(rows.map((r) => r[0]))).toBe("month");
    expect(stepByDates(["2024-01-01", "2025-01-01", "2026-01-01"])).toBe("year");
    expect(stepByDates(["2026-01-01", "2026-04-01", "2026-07-01"])).toBe("quarter");
    expect(stepByDates(["2026-12-07", "2026-12-14", "2026-12-21"])).toBe("week");
    expect(stepByDates(["2026-12-01", "2026-12-02", "2026-12-03"])).toBeUndefined();
    expect(stepByDates(["2026-11-01", "2026-12-01"])).toBeUndefined();
    expect(stepByDates(["2020-01-01", "2023-05-01", "2026-12-01"])).toBeUndefined();
  });
  it("помечен только период с днём расчёта: ни прошлый, ни план вперёд", () => {
    const v = ["2026-11-01", "2026-12-01", "2027-01-01"];
    const segs = incompleteSegments(v, undefined, { today: "2026-12-29", dataUntil: "2026-12-01", start: "2026-11-15" });
    expect(segs.map((s) => s?.reasons ?? null)).toEqual([null, ["now"], null]);
    setLang("ru");
    expect(incompleteNote(segs, undefined, { today: "2026-12-29" }, "ru")).toContain("Неполный месяц");
    expect(incompleteSegments(v, undefined, {})).toEqual([null, null, null]);
    expect(incompleteSegments(v, undefined, { today: "2026-12-31" })[1]?.reasons).toEqual(["now"]);
  });
  it("подпись стоит один раз, в обоих видах, и число с подписью не трогает", () => {
    const ctx = { theme: "polosa" as const, width: 600, incompleteFor: (rs: unknown[][]) => rs.map((r) => r[0] === "2026-12-01") };
    for (const chart of [{ type: "line", x: "m", y: ["a_sum", "b_sum"] }, { type: "stacked", x: "m", y: ["a_sum", "b_sum"] }, { type: "combo", x: "m", y: ["a_sum"], lines: ["b_sum"] }] as Chart[]) {
      const view = buildView(chart, cols, rows, LIGHT, "ru", ctx);
      const cats = (view.option!.xAxis as { data: string[] }).data;
      markRunning(view, new Set([cats[2]!]), "ещё идёт", "#777", 600);
      expect(JSON.stringify(view.option).split("ещё идёт").length - 1, chart.type).toBe(1);
    }
    const lab = buildView({ type: "line", x: "m", y: ["a_sum"], look: { labels: "all" } }, cols, rows, LIGHT, "ru", ctx);
    markRunning(lab, new Set([(lab.option!.xAxis as { data: string[] }).data[2]!]), "ещё идёт", "#777", 600);
    expect(JSON.stringify(lab.option)).not.toContain("ещё идёт");
  });
});

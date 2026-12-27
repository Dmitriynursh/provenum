import { describe, expect, it } from "vitest";
import { arrange, assignColors, formatLook, goalInfo, labelPlan, legendPlan, lookNotes, normSort, percentAllowed, planAxis, ruleFor, shiftDecimal, sortAvailability, sumDecimals, subDecimals, unitEditable, COLOR_KEYS, isPlainLook, shadeShare } from "./look";

describe("десятичные строки", () => {
  it("сдвиг точки без потерь", () => {
    expect(shiftDecimal("0.125", 2)).toBe("12.5");
    expect(shiftDecimal("1234567", -3)).toBe("1234.567");
    expect(shiftDecimal("5", -3)).toBe("0.005");
    expect(shiftDecimal("-0.5", 2)).toBe("-50");
  });
  it("сумма и разность", () => {
    expect(sumDecimals(["0.1", "0.2"])).toBe("0.3");
    expect(sumDecimals(["10", "-12.5"])).toBe("-2.5");
    expect(subDecimals("100", "30.25")).toBe("69.75");
  });
});

describe("формат числа", () => {
  it("знаки и сокращение", () => {
    expect(formatLook("1234567.891", null, { decimals: 1, scale: "million" }, "ru").short).toBe("1,2 млн");
    expect(formatLook("1234567.891", null, { decimals: 0, scale: "thousand" }, "en").short).toBe("1,235K");
    expect(formatLook("1234567.891", null, { scale: "none", decimals: 2 }, "en").short).toBe("1,234,567.89");
    expect(formatLook("999", null, { scale: "auto" }, "en").short).toBe("999");
    expect(formatLook("25000", null, { scale: "auto" }, "ru").short).toBe("25 тыс.");
  });
  it("полное число всегда есть", () => {
    const s = formatLook("1234567.891", "₸", { decimals: 0, scale: "million" }, "ru");
    expect(s.full).toBe("1\u00a0234\u00a0567,891");
    expect(s.unit).toBe("₸");
  });
  it("проценты показывают 0,12 как 12 %, только доле", () => {
    expect(formatLook("0.12", null, { percent: true, decimals: 0 }, "en").short).toBe("12%");
    expect(formatLook("0.125", "доля", { percent: true, decimals: 1 }, "ru").short).toBe("12,5\u00a0%");
    // уже проценты: повторно не умножаем
    expect(formatLook("12", "%", { percent: true }, "ru").short).toBe("12");
    expect(percentAllowed("%")).toBe(false);
    expect(percentAllowed("₸")).toBe(false);
    expect(percentAllowed(null)).toBe(true);
  });
  it("единица человека только при неизвестной", () => {
    expect(formatLook("5", "₸", { unit: "шт" }, "ru").unit).toBe("₸");
    expect(formatLook("5", null, { unit: "шт" }, "ru").unit).toBe("шт");
    expect(unitEditable("₸")).toBe(false);
    expect(unitEditable(null)).toBe(true);
  });
  it("не число остаётся как есть", () => {
    expect(formatLook("abc", null, undefined, "ru").short).toBe("abc");
    expect(formatLook(null, null, undefined, "ru").short).toBe("");
  });
  it("минус ноль не пишем", () => {
    expect(formatLook("-0.0004", null, { decimals: 2 }, "en").short).toBe("0.00");
  });
});

describe("цвета", () => {
  it("цвет закреплён за значением, а не за местом", () => {
    const all = assignColors(["Алматы", "Астана", "Шымкент", "Актобе"]);
    const some = assignColors(["Шымкент", "Алматы"]);
    expect(some["Алматы"]).toBe(all["Алматы"]);
    expect(some["Шымкент"]).toBe(all["Шымкент"]);
  });
  it("назначенный цвет не меняется, остальным разные", () => {
    const m = assignColors(["a", "b", "c"], { a: "c3" });
    expect(m.a).toBe("c3");
    expect(new Set(Object.values(m)).size).toBe(3);
  });
  it("до восьми значений цвета не повторяются", () => {
    const vals = Array.from({ length: 8 }, (_, i) => `v${i}`);
    expect(new Set(Object.values(assignColors(vals))).size).toBe(8);
    expect(COLOR_KEYS).toHaveLength(8);
  });
});

describe("оси", () => {
  it("у столбцов нижняя граница выше нуля не принимается", () => {
    const p = planAxis("bar", { yMin: "50" }, [60, 70]);
    expect(p.min).toBeUndefined();
    expect(p.rejected).toEqual(["min"]);
    expect(p.notZero).toBe(false);
  });
  it("у линии принимается, с пометкой", () => {
    const p = planAxis("line", { yMin: "50" }, [60, 70]);
    expect(p.min).toBe(50);
    expect(p.notZero).toBe(true);
    expect(lookNotes({ axis: p, thinned: false, hidden: 0 }).map((n) => n.key)).toEqual(["axis_not_zero"]);
  });
  it("точки за границей — пометка", () => {
    const p = planAxis("line", { yMax: "65" }, [60, 70]);
    expect(p.clipped).toBe(true);
    expect(lookNotes({ axis: p, thinned: false, hidden: 0 }).map((n) => n.key)).toContain("axis_clipped");
  });
  it("граница с нулём у столбцов принимается", () => {
    const p = planAxis("bar", { yMin: "-10", yMax: "100" }, [1, 2]);
    expect(p.min).toBe(-10);
    expect(p.max).toBe(100);
  });
  it("минимум не меньше максимума отвергается", () => {
    expect(planAxis("line", { yMin: "10", yMax: "5" }, [1]).rejected).toEqual(["min", "max"]);
  });
});

describe("порядок, предел и «Прочее»", () => {
  const rows = [["a", "10"], ["b", "40"], ["c", "30"], ["d", "20"]] as (string | null)[][];
  it("по значению, затем предел", () => {
    const r = arrange(rows, { x: 0, y: 1, sort: "value_desc", limit: 2 });
    expect(r.rows.map((x) => x[0])).toEqual(["b", "c"]);
    expect(r.order).toEqual([1, 2]);
    expect(r.hidden).toBe(2);
  });
  it("«Прочее» — сумма остальных, только для складываемых", () => {
    const ok = arrange(rows, { x: 0, y: 1, sort: "value_desc", limit: 2, other: true, additive: true });
    expect(ok.other).toEqual({ value: "30", count: 2 });
    expect(ok.hidden).toBe(0);
    const no = arrange(rows, { x: 0, y: 1, sort: "value_desc", limit: 2, other: true, additive: false });
    expect(no.other).toBeNull();
    expect(no.otherWhy).toBe("not_additive");
    expect(no.hidden).toBe(2);
    const mixed = arrange(rows, { x: 0, y: 1, sort: "query", limit: 2, other: true, additive: true, mixedUnits: true });
    expect(mixed.otherWhy).toBe("units");
  });
  it("по подписи и в порядке запроса", () => {
    expect(arrange([["б", "1"], ["а", "2"]], { x: 0, y: 1, sort: "label" }).rows.map((x) => x[0])).toEqual(["а", "б"]);
    expect(arrange(rows, { x: 0, y: 1, sort: "query" }).order).toEqual([0, 1, 2, 3]);
    expect(normSort("странно")).toBe("query");
  });
  it("для дат и линии сортировка по значению недоступна", () => {
    const cols = [{ name: "д", type: "date" as const, unit: null, hidden: false }, { name: "v", type: "decimal" as const, unit: null, hidden: false }];
    expect(sortAvailability({ type: "bar", y: ["v"] }, cols, 0).value).toBe(false);
    expect(sortAvailability({ type: "line", y: ["v"] }, [{ ...cols[0]!, type: "text" }, cols[1]!], 0).value).toBe(false);
    expect(sortAvailability({ type: "bar", y: ["v"] }, [{ ...cols[0]!, type: "text" }, cols[1]!], 0).value).toBe(true);
  });
  it("без предела «Прочее» не нужно", () => {
    expect(arrange(rows, { x: 0, y: 1, sort: "query", other: true, additive: true }).otherWhy).toBe("no_limit");
  });
});

describe("подписи, легенда, цель, правила", () => {
  it("подписи: последняя, все, не помещаются", () => {
    expect(labelPlan("none", 5, 400).show.some(Boolean)).toBe(false);
    expect(labelPlan("last", 5, 400).show).toEqual([false, false, false, false, true]);
    expect(labelPlan("all", 5, 400).show.every(Boolean)).toBe(true);
    const t = labelPlan("all", 30, 220);
    expect(t.thinned).toBe(true);
    expect(t.show[29]).toBe(true);
    expect(t.show.filter(Boolean).length).toBeLessThan(30);
    expect(lookNotes({ axis: planAxis("line", undefined, []), thinned: true, hidden: 0 }).map((n) => n.key)).toEqual(["labels_thinned"]);
  });
  it("легенда", () => {
    expect(legendPlan(undefined, 1, 600)).toBe("none");
    expect(legendPlan(undefined, 3, 600)).toBe("bottom");
    expect(legendPlan({ legend: "right" }, 3, 600)).toBe("right");
    expect(legendPlan({ legend: "right" }, 3, 300)).toBe("bottom");
    expect(legendPlan({ legend: "none" }, 3, 600)).toBe("none");
  });
  it("цель и отклонение", () => {
    const g = goalInfo({ goal: { value: "100", label: "План" } }, "120.5");
    expect(g).toEqual({ value: "100", label: "План", deviation: "20.5", percent: "20.5" });
    expect(goalInfo({ goal: { value: "0" } }, "5")!.percent).toBeNull();
    expect(goalInfo(undefined, "5")).toBeNull();
  });
  it("правила: значок и цвет", () => {
    const rules = [{ column: "v", op: "gt" as const, value: "10", tone: "good" as const }, { column: "v", op: "between" as const, value: "0", to: "10", tone: "warn" as const }];
    expect(ruleFor(rules, "v", "12")!.icon).toBe("▲");
    expect(ruleFor(rules, "v", "5")!.tone).toBe("warn");
    expect(ruleFor(rules, "v", "-5")).toBeNull();
    expect(ruleFor(rules, "w", "12")).toBeNull();
    expect(shadeShare("5", 0, 10)).toBe(0.5);
  });
  it("пустой вид — как раньше", () => {
    expect(isPlainLook(undefined)).toBe(true);
    expect(isPlainLook({})).toBe(true);
    expect(isPlainLook({ labels: "all" })).toBe(false);
  });
});

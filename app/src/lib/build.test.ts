import { describe, expect, it } from "vitest";
import type { BuildOptions } from "../api/types";
import { ROWS, chosenMeasures, initialState, lastYear, periodOk, toPlan } from "./build";

const opts = (over: Partial<BuildOptions> = {}): BuildOptions => ({
  table: "finance.payments", source: "s1", title: "Платежи: главное",
  dates: [{ column: "paid_at", label: "Дата платежа", from: "2024-01-01", until: "2026-11-30" }], grain: "month",
  measures: [
    { column: "amount", label: "Сумма", unit: "₸", agg: "sum", aggs: ["sum", "avg"], suggested: true },
    { column: "share_pct", label: "Доля", unit: "%", agg: "avg", aggs: ["avg"], note: "Складывать нельзя", suggested: true },
    { column: "qty", label: "Количество", unit: null, agg: "sum", aggs: ["sum"], suggested: false },
  ],
  dims: [{ column: "branch", label: "Филиал", distinct: 6, suggested: true }, { column: "method", label: "Способ", distinct: 4, suggested: false }],
  warnings: [], ...over,
});

describe("сборка дашборда: предложение и план", () => {
  it("период по умолчанию — последние полные 12 месяцев до «данные по»", () => {
    expect(lastYear("2026-11-30")).toEqual({ start: "2025-12-01", end: "2026-12-01" });
    expect(lastYear("2026-11-15")).toEqual({ start: "2025-11-01", end: "2026-11-01" });
    expect(lastYear(null)).toBeNull();
  });
  it("предложенное уже отмечено: показатели с функцией, дата, шаг, период, разрезы", () => {
    const s = initialState(opts(), "2026-11-30");
    expect(s.measures).toEqual({ amount: "sum", share_pct: "avg" });
    expect(s.date).toBe("paid_at"); expect(s.grain).toBe("month");
    expect(s.start).toBe("2025-12-01"); expect(s.last).toBe("2026-11-30");
    expect(s.dims).toEqual(["branch"]);
    expect(s.title).toBe("Платежи: главное");
  });
  it("предложенных показателей нет — отмечено число строк; больше 6 и 3 разрезов не берётся", () => {
    expect(initialState(opts({ measures: [] }), null).measures).toEqual({ [ROWS]: "count" });
    const many = Array.from({ length: 9 }, (_, i) => ({ column: `m${i}`, label: `M${i}`, unit: null, agg: "sum" as const, aggs: ["sum" as const], suggested: true }));
    const dims = Array.from({ length: 5 }, (_, i) => ({ column: `d${i}`, label: `D${i}`, distinct: 3, suggested: true }));
    const s = initialState(opts({ measures: many, dims }), null);
    expect(chosenMeasures(s)).toHaveLength(6);
    expect(s.dims).toHaveLength(3);
  });
  it("неизвестная функция от службы заменяется допустимой, экран не падает", () => {
    const o = opts({ measures: [{ column: "x", label: "X", unit: null, agg: "median" as never, aggs: ["sum"], suggested: true }] });
    expect(initialState(o, null).measures).toEqual({ x: "sum" });
  });
  it("нет даты — дашборд без времени и без периода", () => {
    const s = initialState(opts({ dates: [], grain: null }), "2026-11-30");
    expect(s.date).toBeNull();
    expect(toPlan(s)).toMatchObject({ date: null, grain: null, period: null });
    expect(periodOk(s)).toBe(true);
  });
  it("план для службы: конец периода не входит, число строк — column null", () => {
    const s = initialState(opts(), "2026-11-30");
    s.measures[ROWS] = "count";
    expect(toPlan(s)).toEqual({
      date: "paid_at", grain: "month", period: { start: "2025-12-01", end: "2026-12-01" },
      measures: [{ column: "amount", agg: "sum" }, { column: "share_pct", agg: "avg" }, { column: null, agg: "count" }], dims: ["branch"],
    });
  });
  it("конец периода раньше начала не пропускается", () => {
    const s = initialState(opts(), "2026-11-30");
    s.last = "2025-01-01";
    expect(periodOk(s)).toBe(false);
  });
});

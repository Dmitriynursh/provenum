import { describe, expect, it } from "vitest";
import { periodBeyondData, addDays, defaultParam, defaultPeriod, endToLast, lastToEnd, latestDataUntil, needsPeriod, withMissing } from "./params";

declare const process: { env: Record<string, string | undefined> };

describe("период по умолчанию", () => {
  it("данные по последний день месяца: этот месяц", () => expect(defaultPeriod("2025-12-31")).toEqual({ start: "2025-12-01", end: "2026-01-01" }));
  it("данные по середину месяца: предыдущий полный", () => expect(defaultPeriod("2025-03-15")).toEqual({ start: "2025-02-01", end: "2025-03-01" }));
  it("данные по январь: предыдущий декабрь", () => expect(defaultPeriod("2025-01-10")).toEqual({ start: "2024-12-01", end: "2025-01-01" }));
  it("високосный февраль: последний день 29", () => expect(defaultPeriod("2024-02-29")).toEqual({ start: "2024-02-01", end: "2024-03-01" }));
  it("дата неизвестна: периода нет, поля пустые", () => {
    expect(defaultPeriod(null)).toBeNull();
    expect(defaultPeriod(undefined)).toBeNull();
    expect(defaultParam("period").value).toEqual({ start: "", end: "" });
    expect(withMissing("{{period.start}}", [], null)[0]!.value).toEqual({ start: "", end: "" });
  });
  it("параметр period берёт период от dataUntil проекта", () => {
    const p = withMissing("WHERE d >= {{period.start}}", [], latestDataUntil([{ dataUntil: "2024-06-30" }, { dataUntil: "2025-12-31" }, { dataUntil: null }]));
    expect(p[0]!.value).toEqual({ start: "2025-12-01", end: "2026-01-01" });
    expect(defaultParam("other").value).toBe("");
  });
});

describe("период для человека включает последний день", () => {
  it("31 декабря: граница для службы 1 января следующего года", () => {
    expect(lastToEnd("2025-12-31")).toBe("2026-01-01");
    expect(endToLast("2026-01-01")).toBe("2025-12-31");
  });
  it("февраль: 28 и 29", () => {
    expect(lastToEnd("2025-02-28")).toBe("2025-03-01");
    expect(lastToEnd("2024-02-28")).toBe("2024-02-29");
    expect(lastToEnd("2024-02-29")).toBe("2024-03-01");
    expect(endToLast("2024-03-01")).toBe("2024-02-29");
    expect(endToLast("2025-03-01")).toBe("2025-02-28");
  });
  it("период в один день: начало равно последнему дню, граница на день позже", () => {
    expect(lastToEnd("2025-06-15")).toBe("2025-06-16");
    expect(endToLast("2025-06-16")).toBe("2025-06-15");
  });
  it("пустое остаётся пустым, не дата не трогается", () => {
    expect(lastToEnd("")).toBe("");
    expect(endToLast("")).toBe("");
    expect(addDays("не дата", 1)).toBe("не дата");
  });
  it("туда и обратно без сдвига по каждому дню года, в любом поясе браузера", () => {
    const prev = process.env.TZ;
    for (const tz of ["America/Los_Angeles", "Pacific/Auckland", "UTC"]) {
      process.env.TZ = tz;
      let d = "2024-01-01";
      for (let i = 0; i < 400; i++) { expect(endToLast(lastToEnd(d))).toBe(d); expect(lastToEnd(endToLast(d))).toBe(d); d = addDays(d, 1); }
      expect(lastToEnd("2025-12-31")).toBe("2026-01-01");
      expect(lastToEnd("2024-03-30")).toBe("2024-03-31"); // границы перехода на летнее время в Лос-Анджелесе, Окленде и Европе не сдвигают календарь
      expect(lastToEnd("2025-09-27")).toBe("2025-09-28");
    }
    process.env.TZ = prev;
  });
});

describe("период за последней датой данных", () => {
  const v = (end: string) => ({ start: "2025-12-01", end });
  it("раньше даты: нет пометки", () => expect(periodBeyondData(v("2025-12-31"), "2025-12-31")).toBe(false)); // последний день 30.12
  it("ровно по дату: нет пометки", () => expect(periodBeyondData(v("2026-01-01"), "2025-12-31")).toBe(false)); // последний день 31.12
  it("позже на день: пометка", () => expect(periodBeyondData(v("2026-01-02"), "2025-12-31")).toBe(true)); // последний день 01.01
  it("даты данных нет или значение не период: пометки нет", () => {
    expect(periodBeyondData(v("2030-01-01"), null)).toBe(false);
    expect(periodBeyondData(v("2030-01-01"), undefined)).toBe(false);
    expect(periodBeyondData("2025", "2025-12-31")).toBe(false);
  });
});

describe("запросу нужен период, которого ещё нет", () => {
  it("только если период назван в запросе и не описан в анализе", () => {
    expect(needsPeriod("WHERE d >= {{period.start}}", [])).toBe(true);
    expect(needsPeriod("SELECT 1", [])).toBe(false);
    // период стёрли: это выбор человека, изучать нечего
    expect(needsPeriod("WHERE d >= {{period.start}}", [{ name: "period", type: "date_range", value: { start: "", end: "" } }])).toBe(false);
  });
});

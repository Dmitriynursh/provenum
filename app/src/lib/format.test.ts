import { describe, expect, it } from "vitest";
import { compactNumber, formatCell, formatDate, formatDateTime, formatDateValue, formatDecimalString, formatDuration, formatMoney, formatWhen, splitDecimal, tidyDecimal } from "./format";
declare const process: { env: Record<string, string | undefined> };

describe("formatDecimalString", () => {
  it("не теряет знаки у больших точных чисел", () => {
    expect(formatDecimalString("12345678901234567890.123456789", "en")).toBe("12,345,678,901,234,567,890.123456789");
    expect(formatDecimalString("12345678901234567890.12", "ru")).toBe("12\u00a0345\u00a0678\u00a0901\u00a0234\u00a0567\u00a0890,12");
  });
  it("минус и ноль", () => {
    expect(formatDecimalString("-1234.5", "ru")).toBe("\u22121\u00a0234,5");
    expect(formatDecimalString("-0.00", "en")).toBe("0.00");
    expect(formatDecimalString("+7", "en")).toBe("7");
  });
  it("не число возвращает как есть", () => {
    expect(formatDecimalString("abc", "ru")).toBe("abc");
    expect(splitDecimal("1e5")).toBeNull();
  });
  it("обрезка дроби без округления через Number", () => {
    expect(formatDecimalString("1.23456789", "en", 2)).toBe("1.23");
  });
});

describe("compactNumber", () => {
  it("сокращает по языку", () => {
    expect(compactNumber("60100000000", "ru")).toBe("60,1 млрд");
    expect(compactNumber("60100000000", "en")).toBe("60.1B");
    expect(compactNumber("1234567", "ru")).toBe("1,2 млн");
    expect(compactNumber("-2500", "ru")).toBe("\u22122,5 тыс.");
  });
  it("малые числа без сокращения", () => {
    expect(compactNumber("999", "en")).toBe("999");
    expect(compactNumber("12.34", "ru")).toBe("12,3");
  });
  it("точное значение остаётся в подсказке", () => {
    expect(formatDecimalString("60123456789.01", "ru")).toBe("60\u00a0123\u00a0456\u00a0789,01");
  });
});

describe("даты и прочее", () => {
  it("формат по языку", () => {
    expect(formatDate("2026-11-30", "ru")).toBe("30.11.2026");
    expect(formatDate("2026-11-30", "en")).toBe("30 Nov 2026");
    expect(formatDateTime("2026-11-30T09:05:00", "ru")).toBe("30.11.2026 09:05");
    expect(formatDateTime("2026-11-30T09:05:00Z", "ru")).toMatch(/^\d{2}\.\d{2}\.2026 \d{2}:\d{2}$/);
  });
  it("длительность", () => {
    expect(formatDuration(420, "ru")).toBe("420 мс");
    expect(formatDuration(2100, "ru")).toBe("2,1 с");
    expect(formatDuration(2100, "en")).toBe("2.1 s");
  });
  it("деньги строкой", () => { expect(formatMoney("0.06", "ru")).toBe("0,06 $"); expect(formatMoney("10", "en")).toBe("$10.00"); });
  it("ячейки", () => {
    expect(formatCell(null, "text", "ru")).toBe("");
    expect(formatCell(true, "boolean", "en")).toBe("yes");
    expect(formatCell("1234.5", "decimal", "en")).toBe("1,234.5");
    expect(formatCell("2026-11-03", "date", "ru")).toBe("03.11.2026");
  });
  it("относительная дата", () => {
    const now = new Date("2026-12-26T12:00:00");
    expect(formatWhen("2026-12-26T08:00:00", "ru", now)).toBe("сегодня");
    expect(formatWhen("2026-12-25T08:00:00", "en", now)).toBe("yesterday");
    expect(formatWhen("2026-12-01T08:00:00", "ru", now)).toBe("01.12.2026");
  });
});

import { sumDecimals } from "./format";
describe("итоги и пояс проекта", () => {
  it("точная сумма без Number", () => {
    expect(sumDecimals(["0.1", "0.2"])).toBe("0.3");
    expect(sumDecimals(["12345678901234567890.5", "-0.5", null, "x"])).toBe("12345678901234567890.0");
    expect(sumDecimals([])).toBe("0");
    expect(sumDecimals(["-1.25", "0.25"])).toBe("-1.00");
  });
  it("время UTC показывается в поясе проекта", () => {
    expect(formatDateTime("2026-12-26T03:28:00Z", "ru", "Asia/Almaty")).toBe("26.12.2026 08:28");
    expect(formatDateTime("2026-12-26T03:28:00Z", "en", "America/New_York")).toBe("25 Dec 2026 22:28");
  });
});

describe("даты: шаг только из dateStep", () => {
  it("без шага полная дата, в том числе первое число", () => {
    expect(formatDateValue("2025-01-01", "date", undefined, "ru")).toBe("01.01.2025");
    expect(formatDateValue("2025-01-17", "date", undefined, "en")).toBe("17 Jan 2025");
    expect(formatDateValue("2025-02-01", "date", undefined, "en")).toBe("1 Feb 2025");
  });
  it("время показывается, если оно не полночь или колонка timestamp", () => {
    expect(formatDateValue("2025-01-17T10:30:00", "date", undefined, "ru")).toBe("17.01.2025 10:30");
    expect(formatDateValue("2025-01-17T00:00:00", "date", undefined, "ru")).toBe("17.01.2025");
    expect(formatDateValue("2025-01-17T00:00:00", "datetime", undefined, "ru")).toBe("17.01.2025 00:00");
  });
  it("шаг из dateStep", () => {
    expect(formatDateValue("2025-01-01", "date", "month", "ru")).toBe("янв 2025");
    expect(formatDateValue("2025-01-01", "date", "month", "en")).toBe("Jan 2025");
    expect(formatDateValue("2025-01-01", "date", "year", "ru")).toBe("2025");
    expect(formatDateValue("2025-04-01", "date", "quarter", "ru")).toBe("II кв. 2025");
    expect(formatDateValue("2025-04-01", "date", "quarter", "en")).toBe("Q2 2025");
    expect(formatDateValue("2025-01-06", "date", "week", "ru")).toBe("неделя с 06.01.2025");
    expect(formatDateValue("2025-01-06", "date", "week", "en")).toBe("week of 6 Jan 2025");
    expect(formatDateValue("не дата", "date", "month", "ru")).toBe("не дата");
  });
  it("английский не пишет 02/01/2025", () => { expect(formatDate("2025-02-01", "en")).toBe("1 Feb 2025"); });
});

describe("время с поясом показывается как написано", () => {
  const prev = process.env.TZ;
  it.each(["America/Los_Angeles", "Asia/Tokyo", "UTC"])("пояс компьютера %s не влияет", (tz) => {
    process.env.TZ = tz;
    expect(formatDateValue("2025-01-01T00:00:00+05:00", "datetime", "month", "ru")).toBe("янв 2025");
    expect(formatDateValue("2025-01-01T00:00:00+05:00", "datetime", "year", "ru")).toBe("2025");
    expect(formatDateValue("2025-01-01T00:00:00+05:00", "datetime", undefined, "ru")).toBe("01.01.2025 00:00");
    expect(formatDateValue("2025-01-01T23:30:00-08:00", "datetime", undefined, "en")).toBe("1 Jan 2025 23:30");
    process.env.TZ = prev;
  });
  it("служебная отметка переводится в пояс проекта", () => {
    expect(formatDateTime("2025-01-01T00:00:00Z", "ru", "Asia/Almaty")).toBe("01.01.2025 05:00");
  });
});

describe("tidyDecimal", () => {
  it("длинный хвост дроби округляется, короткий и малые числа остаются", () => {
    const t = (x: string) => tidyDecimal(x, "ru").replace(/\u00a0/g, " ");
    expect([t("19791.200751445087"), t("50.7000000000000000"), t("49.0000000000000000")]).toEqual(["19 791,20", "50,70", "49,00"]);
    expect([t("3423877.73"), t("1.2345"), t("12"), t("-0.0001234567")]).toEqual(["3 423 877,73", "1,2345", "12", "\u22120,000123"]);
    expect([t("0.0000000"), t("не число")]).toEqual(["0,00", "не число"]);
  });
});

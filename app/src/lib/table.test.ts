import { describe, expect, it } from "vitest";
import { MAX_SCROLL_H, PAGE_SIZE, ROW_H, contentHeight, pagesFor, toTsv, visibleRange } from "./table";

describe("прокрутка миллиона строк", () => {
  it("высота ограничена", () => {
    expect(contentHeight(1_000_000)).toBe(MAX_SCROLL_H);
    expect(contentHeight(10)).toBe(10 * ROW_H);
  });
  it("малая таблица: прямой расчёт", () => {
    const r = visibleRange(95, 300, 100);
    expect(r.topRow).toBe(3);
    expect(r.first).toBe(0);
    expect(r.shift).toBe(3 * ROW_H + 5);
  });
  it("большая таблица: начало и конец достижимы", () => {
    const start = visibleRange(0, 400, 1_000_000);
    expect(start.first).toBe(0);
    const end = visibleRange(MAX_SCROLL_H, 400, 1_000_000);
    expect(end.last).toBe(1_000_000);
    const mid = visibleRange(MAX_SCROLL_H / 2, 400, 1_000_000);
    expect(mid.topRow).toBeGreaterThan(450_000);
    expect(mid.topRow).toBeLessThan(550_000);
  });
  it("нужные страницы", () => {
    expect(pagesFor(0, 10)).toEqual([0]);
    expect(pagesFor(PAGE_SIZE - 2, PAGE_SIZE + 2)).toEqual([0, 1]);
    expect(pagesFor(5, 5)).toEqual([]);
  });
  it("пустая таблица", () => { expect(visibleRange(0, 300, 0).last).toBe(0); });
  it("копирование: кавычки и табуляция", () => {
    expect(toTsv(["a", "b"], [["x\ty", 'say "hi"']])).toBe('a\tb\n"x\ty"\t"say ""hi"""');
  });
});

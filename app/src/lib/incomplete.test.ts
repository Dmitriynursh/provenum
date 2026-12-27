import { describe, expect, it } from "vitest";
import { setLang } from "../i18n";
import { incompleteNote, incompleteSegments, lastDay } from "./incomplete";

const seg = (v: string, step: "week" | "month" | "quarter" | "year", span = {}) => incompleteSegments([v], step, span)[0];

describe("неполные отрезки", () => {
  it("последний день отрезка: неделя понедельник–воскресенье, месяцы 28, 29, 30, 31, переход года", () => {
    expect(lastDay("2024-07-29", "week")).toBe("2024-08-04");
    expect(lastDay("2024-12-30", "week")).toBe("2025-01-05");
    expect(lastDay("2023-02-01", "month")).toBe("2023-02-28");
    expect(lastDay("2024-02-01", "month")).toBe("2024-02-29");
    expect(lastDay("2024-04-01", "month")).toBe("2024-04-30");
    expect(lastDay("2024-01-01", "month")).toBe("2024-01-31");
    expect(lastDay("2024-12-01", "month")).toBe("2024-12-31");
    expect(lastDay("2024-10-01", "quarter")).toBe("2024-12-31");
    expect(lastDay("2024-01-01", "quarter")).toBe("2024-03-31");
    expect(lastDay("2024-01-01", "year")).toBe("2024-12-31");
  });
  it("данные кончились раньше конца отрезка: отрезок неполный, на границе недели полный", () => {
    expect(seg("2024-07-29", "week", { dataUntil: "2024-07-29" })?.reasons).toEqual(["data"]); // в неделе один день
    expect(seg("2024-07-29", "week", { dataUntil: "2024-08-03" })?.reasons).toEqual(["data"]); // нет воскресенья
    expect(seg("2024-07-29", "week", { dataUntil: "2024-08-04" })).toBeNull(); // последний день данных = воскресенье
    expect(seg("2024-07-22", "week", { dataUntil: "2024-07-29" })).toBeNull();
    expect(seg("2024-02-01", "month", { dataUntil: "2024-02-28" })?.reasons).toEqual(["data"]); // в високосном нет 29-го
    expect(seg("2024-02-01", "month", { dataUntil: "2024-02-29" })).toBeNull();
    expect(seg("2023-02-01", "month", { dataUntil: "2023-02-28" })).toBeNull();
    expect(seg("2024-04-01", "month", { dataUntil: "2024-04-29" })?.reasons).toEqual(["data"]);
    expect(seg("2024-04-01", "month", { dataUntil: "2024-04-30" })).toBeNull();
    expect(seg("2024-12-30", "week", { dataUntil: "2025-01-04" })?.reasons).toEqual(["data"]); // неделя через границу года
    expect(seg("2024-10-01", "quarter", { dataUntil: "2024-12-30" })?.reasons).toEqual(["data"]);
    expect(seg("2024-01-01", "year", { dataUntil: "2025-06-01" })).toBeNull();
  });
  it("период с середины недели и с обрезанным концом", () => {
    expect(seg("2024-04-01", "week", { start: "2024-04-03" })?.reasons).toEqual(["start"]);
    expect(seg("2024-04-08", "week", { start: "2024-04-03" })).toBeNull();
    expect(seg("2024-07-22", "week", { end: "2024-08-01" })).toBeNull(); // 22–28 июля целиком внутри
    expect(seg("2024-07-29", "week", { end: "2024-08-01" })?.reasons).toEqual(["end"]); // 29.07–31.07 и дальше обрезано
    expect(seg("2024-07-29", "week", { end: "2024-08-05" })).toBeNull(); // конец периода не входит: последний день 4 августа
    expect(seg("2024-07-01", "month", { start: "2024-07-01", end: "2024-08-01" })).toBeNull();
    expect(seg("2024-04-01", "month", { start: "2024-04-15" })?.reasons).toEqual(["start"]);
    expect(seg("2024-07-29", "week", { dataUntil: "2024-07-29", end: "2024-08-01", start: "2024-07-29" })?.reasons).toEqual(["data", "end"]);
  });
  it("без шага и без границ ничего не угадываем", () => {
    expect(incompleteSegments(["2024-07-29"], undefined, { dataUntil: "2024-07-29" })).toEqual([null]);
    expect(seg("2024-07-29", "week", {})).toBeNull(); // период и данные неизвестны
    expect(seg("2024-07-29", "week", { dataUntil: null, start: null, end: null })).toBeNull();
    expect(incompleteSegments([null, "не дата", "2024-07-29T00:00:00+05:00"], "week", { dataUntil: "2024-07-29" }).map((x) => !!x)).toEqual([false, false, true]);
  });
  it("строка под графиком на обоих языках", () => {
    const span = { dataUntil: "2024-07-29" };
    const one = incompleteSegments(["2024-07-22", "2024-07-29"], "week", span);
    setLang("ru");
    expect(incompleteNote(one, "week", span, "ru")).toBe("Неполная неделя с 29.07.2024: данные по 29.07.2024");
    setLang("en");
    expect(incompleteNote(one, "week", span, "en")).toBe("Incomplete week from 29 Jul 2024: data until 29 Jul 2024");
    const two = incompleteSegments(["2024-04-01", "2024-07-29"], "week", { ...span, start: "2024-04-03" });
    setLang("ru");
    expect(incompleteNote(two, "week", { ...span, start: "2024-04-03" }, "ru")).toContain("Неполные недели (2): с 01.04.2024 (период начинается 03.04.2024); с 29.07.2024 (данные по 29.07.2024)");
    expect(incompleteNote([null], "week", span, "ru")).toBe("");
  });
});

import { buildOption, type Colors } from "./chartOption";
describe("график с неполной точкой", () => {
  const colors: Colors = { ink: "#000", mut: "#666", line: "#ddd", pos: "#3b55e6", neg: "#e0523f", card: "#fff", palette: ["#3b55e6", "#8aa0f0"] };
  const cols = [{ name: "неделя", type: "date" as const, unit: null, hidden: false, dateStep: "week" as const }, { name: "выручка", type: "decimal" as const, unit: null, hidden: false }];
  const rows = [["2024-07-15", "100"], ["2024-07-22", "110"], ["2024-07-29", "30"]];
  it("линия: последняя точка вынесена в пунктирный ряд с пустым маркером, обычный ряд её не рисует", () => {
    const o = buildOption({ type: "line", x: "неделя", y: ["выручка"] }, cols, rows, colors, "ru", false, [false, false, true]) as { series: { data: unknown[]; lineStyle?: { type?: string } }[] };
    expect(o.series).toHaveLength(2);
    expect(o.series[0]!.data).toEqual([100, 110, null]);
    expect(o.series[1]!.lineStyle?.type).toBe("dashed");
    expect((o.series[1]!.data[2] as { value: number }).value).toBe(30);
    expect((o.series[1]!.data[1] as { symbol: string }).symbol).toBe("none"); // сосед соединяет пунктир, маркера нет
  });
  it("столбики: неполный бледнее; без неполных график прежний", () => {
    const b = buildOption({ type: "stacked", x: "неделя", y: ["выручка"] }, cols, rows, colors, "ru", false, [false, false, true]) as { series: { data: unknown[] }[] };
    expect((b.series[0]!.data[2] as { itemStyle: { opacity: number } }).itemStyle.opacity).toBeLessThan(0.5);
    const l = buildOption({ type: "line", x: "неделя", y: ["выручка"] }, cols, rows, colors, "ru", false) as { series: unknown[] };
    expect(l.series).toHaveLength(1);
  });
});

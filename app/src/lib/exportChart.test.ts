import { PALETTE } from "./look";
import { describe, expect, it } from "vitest";
import type { ResultColumn } from "../api/types";
import { chartSvg } from "./exportChart";

const col = (name: string, type: ResultColumn["type"], unit: string | null = null): ResultColumn => ({ name, type, unit, hidden: false });
const cols = [col("месяц", "date"), col("поступило", "decimal", "млн ₸"), col("выбыло", "decimal", "млн ₸"), col("корректировки", "decimal", "млн ₸")];
const rows = [["2025-01-01", "10", "8", "1"], ["2025-02-01", "12", "9", "-1"], ["2025-03-01", "15", "11", "2"]];

describe("графики для выгрузки", () => {
  it("образцы для проверки службой: тот же файл читает tests/service/test_svg_from_window.py", async () => {
    for (const type of ["line", "stacked", "area", "pie", "scatter", "bar"] as const) {
      const svg = chartSvg({ type, x: "месяц", y: type === "bar" ? ["корректировки"] : ["поступило", "выбыло"] }, cols, rows, "ru")!;
      await expect(svg.replace(/([" #])c\d+-/g, "$1c0-")).toMatchFileSnapshot(`../../../tests/service/window_charts/${type}.svg`);
    }
  });
  it("у двух графиков на одной странице имена внутри рисунков не совпадают", () => {
    const ids = () => [...chartSvg({ type: "line", x: "месяц", y: ["поступило"] }, cols, rows, "ru")!.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]);
    const a = ids(), b = ids();
    expect(a.length).toBeGreaterThan(0);
    expect(a.filter((x) => b.includes(x))).toEqual([]);
  });
  it("линия с тремя рядами: три отдельные линии, легенда и единица", () => {
    const svg = chartSvg({ type: "line", x: "месяц", y: ["поступило", "выбыло", "корректировки"] }, cols, rows, "ru")!;
    expect(svg.startsWith("<svg")).toBe(true);
    for (const n of ["поступило", "выбыло", "корректировки", "млн ₸"]) expect(svg).toContain(n);
    // три линии рядов, у каждой свой цвет
    const colors = PALETTE.signal.slice(0, 3); // проверенный набор стиля: соседние ряды различимы и при нарушениях цветового зрения
    for (const c of colors) expect(svg.toLowerCase()).toContain(c);
  });
  it("без скриптов и внешних ссылок", () => {
    for (const type of ["line", "stacked", "area", "pie", "scatter", "bar"] as const) {
      const svg = chartSvg({ type, x: "месяц", y: ["поступило", "выбыло"] }, cols, rows, "en")!;
      expect(svg, type).not.toMatch(/<script|href=|http:\/\/(?!www\.w3\.org)|https:|onload|<animate/i);
    }
  });
  it("столбцы-отклонения в один ряд рисуются своей раскладкой, таблица и число картинкой не рисуются", () => {
    const bars = chartSvg({ type: "bar", x: "месяц", y: ["корректировки"] }, cols, rows, "ru")!;
    expect(bars).toContain("<rect");
    expect(chartSvg({ type: "table", y: [] }, cols, rows, "ru")).toBeNull();
    expect(chartSvg({ type: "number", y: ["поступило"] }, cols, rows, "ru")).toBeNull();
    expect(chartSvg({ type: "line", y: [] }, cols, [], "ru")).toBeNull();
  });
  it("значения в тексте подписи экранируются", () => {
    const bad = chartSvg({ type: "bar", x: "месяц", y: ["корректировки"] }, cols, [["<b>x</b>", "1", "1", "1"]], "ru")!;
    expect(bad).not.toContain("<b>x</b>");
  });
  it("0.5.0: в «Полосе» рост не красный, в других стилях цвета знаков прежние", () => {
    const cs = [{ name: "м", type: "text" as const }, { name: "v", type: "integer" as const }];
    const draw = (style: "signal" | "polosa", b: number) => chartSvg({ type: "bar", x: "м", y: ["v"] }, cs as never, [["а", 5], ["б", b]], "ru", undefined, { style })!.match(/<rect[^>]*fill="(#\w+)"/g)!.map((x) => x.slice(-8, -1));
    expect(draw("polosa", -3)).toEqual(["#1f5fd0", "#d43a1c"]);
    expect(draw("polosa", 3)).toEqual(["#d43a1c", "#d43a1c"]);
    expect(draw("signal", -3)).toEqual(["#2b43e6", "#d9553f"]);
  });
});

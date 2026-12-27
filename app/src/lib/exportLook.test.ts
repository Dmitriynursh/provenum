import { beforeAll, describe, expect, it } from "vitest";
import type { Bins, Cell, ResultColumn } from "../api/types";
import { chartSvg, wrap } from "./exportChart";
import { loadWorld } from "./worldMap";

const c = (name: string, type: ResultColumn["type"], unit: string | null = null, extra: Partial<ResultColumn> = {}): ResultColumn => ({ name, type, unit, hidden: false, ...extra });
const cols = [c("филиал", "text"), c("выручка", "decimal", "₸", { additive: true }), c("заказы", "integer", "шт", { additive: true })];
const rows: Cell[][] = [["Алматы", "100.50", 10], ["Астана", "300", 30], ["Шымкент", "50", 5], ["Актобе", "200", 20], ["Атырау", "10", 1]];

beforeAll(async () => { await loadWorld(); });

describe("выгрузка: вид и новые виды рисуются тем же кодом", () => {
  it("столбцы списком: порядок, предел, «Прочее», формат и цель в файле", () => {
    const svg = chartSvg({ type: "bar", x: "филиал", y: ["выручка"], sort: "value_desc", limit: 2, other: true, look: { format: { decimals: 0, scale: "none" }, goal: { value: "150", label: "План" }, colors: { выручка: "c2" } } }, cols, rows, "ru")!;
    expect(svg.indexOf("Астана")).toBeLessThan(svg.indexOf("Актобе"));
    expect(svg).toContain("Прочее");
    expect(svg).toContain("План");
    expect(svg.toLowerCase()).toContain("#f47230"); // c2
    expect(svg).not.toContain("Алматы");
  });
  it("длинная пометка переносится, подпись цели не срезана краем", () => {
    const svg = chartSvg({ type: "bar", x: "филиал", y: ["выручка"], look: { goal: { value: "150", label: "План" } } }, cols, rows, "ru")!;
    const h = Number(/height="(\d+)"/.exec(svg)![1]), y = Number(/y="([\d.]+)"[^>]*>План/.exec(svg)![1]);
    expect(h).toBeGreaterThanOrEqual(y + 4);
    const w = wrap(["один два три четыре пять", "коротко"], 12);
    expect(w).toEqual(["один два три", "четыре пять", "коротко"]);
  });
  it("крупное число: доля в процентах, правило значком и цель с отклонением", () => {
    const nc = [c("доля", "decimal")];
    const svg = chartSvg({ type: "number", y: ["доля"], look: { format: { percent: true, decimals: 1 }, goal: { value: "0.2", label: "План" }, rules: [{ column: "доля", op: "lt", value: "0.2", tone: "bad" }] } }, nc, [["0.125"]], "ru")!;
    const text = svg.replace(/<[^>]+>/g, "").replace(/&#160;|\u00a0/g, " ");
    expect(text).toContain("▼ 12,5 %");
    expect(text).toContain("План: 20,0 %");
    expect(text).toContain("▼ −7,5 %");
    expect(chartSvg({ type: "number", y: ["доля"] }, nc, [["0.125"]], "ru")).toBeNull(); // без вида хватает таблицы
  });
  it("«Прочее» без права: пометка в файле", () => {
    const nc = cols.map((x) => ({ ...x, additive: false }));
    const svg = chartSvg({ type: "bar", x: "филиал", y: ["выручка"], sort: "value_desc", limit: 2, other: true }, nc, rows, "ru")!;
    expect(svg).not.toMatch(/>Прочее</); // строки «Прочее» нет, есть только пометка
    expect(svg).toContain("не показано");
  });
  it("линия с границей не с нуля: пометка и цель", () => {
    const mc = [c("м", "date", null, { dateStep: "month" }), cols[1]!];
    const mr: Cell[][] = [["2025-01-01", "60"], ["2025-02-01", "70"], ["2025-03-01", "65"]];
    const svg = chartSvg({ type: "line", x: "м", y: ["выручка"], look: { yMin: "50", goal: { value: "68", label: "Цель" } } }, mc, mr, "ru")!;
    expect(svg).toContain("Ось начинается не с нуля");
    expect(svg).toContain("Цель");
  });
  it("combo с разными единицами: два графика, одна ось времени, нет второй оси", () => {
    const cc = [c("м", "text"), cols[1]!, cols[2]!];
    const svg = chartSvg({ type: "combo", x: "м", y: ["выручка"], lines: ["заказы"] }, cc, [["янв", "100", 10], ["фев", "120", 12]], "ru")!;
    expect(svg).toContain("графика два");
    expect(svg).toContain("₸");
    expect(svg).toContain("шт");
  });
  it("funnel, waterfall, histogram, map рисуются", () => {
    const f = chartSvg({ type: "funnel", x: "этап", y: ["людей"] }, [c("этап", "text"), c("людей", "integer")], [["Визит", 100], ["Заявка", 40], ["Оплата", 10]], "ru")!;
    expect(f).toContain("Заявка");
    const w = chartSvg({ type: "waterfall", x: "статья", y: ["сумма"], total: "Итого" }, [c("статья", "text"), c("сумма", "decimal", "₸")], [["Продажи", "100"], ["Скидки", "-20"], ["Итого", "81"]], "ru", undefined, { wf: { steps: [{ label: "Продажи", value: "100", at: 0 }, { label: "Скидки", value: "-20", at: 1 }], total: "81", totalFrom: "data", totalAt: 2, check: { expected: "81", sum: "80", diff: "1", ok: false }, truncated: false, more: false } })!;
    expect(w).toContain("расхождение");
    const bins: Bins = { edges: ["0", "10", "20"], counts: [3, 5], nulls: 0, total: 8, truncated: true };
    const h = chartSvg({ type: "histogram", y: ["сумма"] }, [c("сумма", "decimal", "₸")], [], "ru", undefined, { bins })!;
    expect(h).toContain("обрезан");
    const m = chartSvg({ type: "map", place: "страна", y: ["продажи"] }, [c("страна", "text"), c("продажи", "decimal")], [["Казахстан", "10"], ["Атлантида", "1"]], "ru")!;
    expect(m).toContain("Атлантида");
    expect(m).toContain("<path");
  });
  it("без скриптов и внешних ссылок, как у прежних видов", () => {
    const svgs = [
      chartSvg({ type: "bar", x: "филиал", y: ["выручка"], look: { labels: "all" } }, cols, rows, "en")!,
      chartSvg({ type: "map", place: "страна", y: ["продажи"] }, [c("страна", "text"), c("продажи", "decimal")], [["KZ", "10"]], "en")!,
      chartSvg({ type: "funnel", x: "этап", y: ["людей"] }, [c("этап", "text"), c("людей", "integer")], [["a", 3], ["b", 2]], "en")!,
    ];
    for (const s of svgs) expect(s).not.toMatch(/<script|href=|http:\/\/(?!www\.w3\.org)|https:|onload|<animate/i);
  });
  it("разные единицы в рядах: в файле по графику на единицу и пометка, как на экране", () => {
    const uc = [c("м", "text"), c("выручка", "decimal", "₸"), c("продаж", "integer", "шт")];
    const svg = chartSvg({ type: "line", x: "м", y: ["выручка", "продаж"] }, uc, [["янв", "100", 5], ["фев", "120", 6]], "ru")!;
    expect(svg).toContain("у каждой свой график");
    expect(svg).toContain("₸");
    expect(svg).toContain("шт");
  });
  it("сводная картинкой не рисуется: в файле таблица", () => {
    expect(chartSvg({ type: "pivot", rows: ["филиал"], cols: [], y: ["выручка"] }, cols, rows, "ru")).toBeNull();
  });
});

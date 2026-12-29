import { describe, expect, it } from "vitest";
import type { ResultColumn } from "../api/types";
import { buildOption, mixedUnits, niceAxis, resolveColumns, tickFormatter, rowCap } from "./chartOption";

const col = { ink: "#000", mut: "#111", line: "#222", pos: "#333", neg: "#444", card: "#fff", palette: ["#000"] };
const c = (name: string, type: ResultColumn["type"]): ResultColumn => ({ name, type, unit: null, hidden: false });
type Opt = { yAxis: { axisLabel: { formatter: (v: number) => string } }; series: { lineStyle: { width: number }; symbolSize?: number; areaStyle?: unknown }[] };

describe("график", () => {
  const cats = [c("группа", "text"), c("значение", "decimal")];
  const rows = [["а", "1"], ["б", "3"]];
  it("числа оси по языку окна", () => {
    const small = [["а", "0.5"], ["б", "2.2"]];
    const o = buildOption({ type: "bar", x: "группа", y: ["значение"] }, cats, small, col, "ru") as unknown as Opt;
    // значения до 2,2: шаг 0,5, подписи с одним знаком и без повторов
    expect(o.yAxis.axisLabel.formatter(2.5)).toBe("2,5");
    const e = buildOption({ type: "bar", x: "группа", y: ["значение"] }, cats, small, col, "en") as unknown as Opt;
    expect(e.yAxis.axisLabel.formatter(2.5)).toBe("2.5");
    const big = buildOption({ type: "bar", x: "группа", y: ["значение"] }, cats, [["а", "3500"], ["б", "9000"]], col, "ru") as unknown as Opt;
    expect(big.yAxis.axisLabel.formatter(2000)).toBe("2 тыс.");
  });
  it("линия по категориям не соединяет точки и не заливает область", () => {
    const o = buildOption({ type: "area", x: "группа", y: ["значение"] }, cats, rows, col, "ru") as unknown as Opt;
    expect(o.series[0]!.lineStyle.width).toBe(0);
    expect(o.series[0]!.areaStyle).toBeUndefined();
  });
  it("линия по датам соединяет точки", () => {
    const o = buildOption({ type: "line", x: "день", y: ["значение"] }, [c("день", "date"), c("значение", "decimal")], [["2026-11-01", "1"], ["2026-11-02", "2"]], col, "ru") as unknown as Opt;
    expect(o.series[0]!.lineStyle.width).toBe(2);
  });
});

describe("подписи оси не повторяются", () => {
  const labels = (min: number, max: number, lang: "ru" | "en" = "ru") => {
    const n = niceAxis(min, max);
    const f = tickFormatter(n.interval, Math.max(Math.abs(n.min), Math.abs(n.max)), lang);
    const out: string[] = [];
    for (let v = n.min; v <= n.max + 1e-9; v += n.interval) out.push(f(+v.toPrecision(12)));
    return out;
  };
  const cases: [string, number, number][] = [
    ["десятые доли (шаг 0,5)", 0, 2.2], ["проценты", -3.2, 12.4], ["малые числа", 0, 0.0004], ["тысячи", 0, 9000], ["десятки тысяч", 0, 48000],
    ["миллионы", 0, 50830985], ["миллиарды", 0, 7.2e9], ["отрицательные", -455, 92], ["шаг 2,5", 0, 12], ["почти одинаковые", 100.1, 100.4],
  ];
  for (const [name, a, b] of cases) {
    for (const lang of ["ru", "en"] as const) {
      it(`${name} (${lang})`, () => {
        const l = labels(a, b, lang);
        expect(l.length).toBeGreaterThan(2);
        expect(new Set(l).size, l.join(" | ")).toBe(l.length);
      });
    }
  }
  it("шаг 0,5 даёт один знак, миллионы сокращаются", () => {
    expect(labels(0, 2.2)).toContain("0,5");
    expect(labels(0, 50830985).at(-1)).toMatch(/млн$/);
    expect(labels(0, 0.0004)[1]).toBe("0,0001");
  });
});

describe("разные единицы на одной оси", () => {
  const cur = [c("валюта", "text"), c("сумма", "decimal")];
  it("разбивка по колонке валюты или единицы помечается", () => {
    expect(mixedUnits({ type: "bar", x: "валюта", y: ["сумма"] }, cur)).toBe(true);
    expect(mixedUnits({ type: "line", x: "месяц", y: ["сумма"], series: "currency" }, [c("месяц", "date"), c("сумма", "decimal"), c("currency", "text")])).toBe(true);
    expect(mixedUnits({ type: "bar", x: "группа", y: ["значение"] }, [c("группа", "text"), c("значение", "decimal")])).toBe(false);
    expect(mixedUnits({ type: "table", x: "валюта", y: [] }, cur)).toBe(false);
  });
});

describe("даты на оси и в легенде", () => {
  const withStep = (step?: "month"): ResultColumn[] => [{ ...c("месяц", "date"), dateStep: step }, c("сумма", "decimal"), c("тип", "text")];
  const monthly = [["2025-01-01", "1", "a"], ["2025-02-01", "2", "a"], ["2025-03-01", "3", "a"]];
  it("с dateStep месяцы подписаны «янв 2025»", () => {
    const o = buildOption({ type: "line", x: "месяц", y: ["сумма"] }, withStep("month"), monthly, col, "ru") as unknown as { xAxis: { data: string[] } };
    expect(o.xAxis.data).toEqual(["янв 2025", "фев 2025", "мар 2025"]);
    const e = buildOption({ type: "line", x: "месяц", y: ["сумма"] }, withStep("month"), monthly, col, "en") as unknown as { xAxis: { data: string[] } };
    expect(e.xAxis.data).toEqual(["Jan 2025", "Feb 2025", "Mar 2025"]);
  });
  it("без dateStep месяцы подряд подписаны месяцем: первые числа говорят то же самое", () => {
    const o = buildOption({ type: "line", x: "месяц", y: ["сумма"] }, withStep(), monthly, col, "ru") as unknown as { xAxis: { data: string[] } };
    expect(o.xAxis.data).toEqual(["янв 2025", "фев 2025", "мар 2025"]);
    const e = buildOption({ type: "line", x: "месяц", y: ["сумма"] }, withStep(), monthly, col, "en") as unknown as { xAxis: { data: string[] } };
    expect(e.xAxis.data).toEqual(["Jan 2025", "Feb 2025", "Mar 2025"]);
  });
  it("первая страница из первых чисел, дальше обычные дни: день не теряется", () => {
    const rows = [["2025-01-01", "1", "a"], ["2025-02-01", "2", "a"], ["2025-01-17", "3", "a"]];
    const o = buildOption({ type: "bar", x: "месяц", y: ["сумма", "сумма"] }, withStep(), rows, col, "ru") as unknown as { xAxis: { data: string[] } };
    expect(o.xAxis.data).toEqual(["01.01.2025", "01.02.2025", "17.01.2025"]);
  });
  it("серия по дате: имена в легенде по dateStep", () => {
    const cols = [c("тип", "text"), c("сумма", "decimal"), { ...c("месяц", "date"), dateStep: "month" as const }];
    const o = buildOption({ type: "line", x: "тип", y: ["сумма"], series: "месяц" }, cols, [["a", "1", "2025-01-01"], ["a", "2", "2025-02-01"]], col, "ru") as unknown as { series: { name: string }[] };
    expect(o.series.map((s) => s.name)).toEqual(["янв 2025", "фев 2025"]);
  });
});

describe("unitKey вместо угадывания по имени", () => {
  it("поле есть: имя колонки не важно", () => {
    const k = (name: string, unitKey: boolean): ResultColumn => ({ ...c(name, "text"), unitKey });
    expect(mixedUnits({ type: "bar", x: "curr_code", y: ["сумма"] }, [k("curr_code", true), { ...c("сумма", "decimal"), unitKey: false }])).toBe(true);
    expect(mixedUnits({ type: "bar", x: "currency", y: ["сумма"] }, [k("currency", false), { ...c("сумма", "decimal"), unitKey: false }])).toBe(false);
  });
  it("поля нет: по имени, как раньше", () => {
    expect(mixedUnits({ type: "bar", x: "валюта", y: ["сумма"] }, [c("валюта", "text"), c("сумма", "decimal")])).toBe(true);
  });
});

describe("колонки other", () => {
  it("в график как величина не берутся, даже если названы явно", () => {
    const cols = [{ name: "k", type: "text", unit: null, hidden: false }, { name: "d", type: "other", unit: null, hidden: false }, { name: "n", type: "integer", unit: null, hidden: false }] as never;
    const r = resolveColumns({ type: "bar", x: "k", y: ["d", "n"] } as never, cols);
    expect(r.y).toEqual([2]);
  });
});

describe("подписи оси", () => {
  it("ноль без суффикса", () => {
    expect(tickFormatter(5000, 20000, "ru")(0)).toBe("0");
    expect(tickFormatter(5000, 20000, "en")(0)).toBe("0");
    expect(tickFormatter(5000, 20000, "ru")(10000)).toBe("10 тыс.");
  });
});

describe("сколько строк показывает график в плитке", () => {
  const cols = [c("неделя", "date"), c("сумма", "decimal"), c("тип", "text")];
  it("линия и область не обрезаются по высоте плитки, столбики обрезаются", () => {
    for (const type of ["line", "area", "pie"] as const) expect(rowCap({ type, x: "неделя", y: ["сумма"] }, cols, 11)).toBe(Infinity);
    expect(rowCap({ type: "bar", x: "неделя", y: ["сумма"], series: "тип" }, cols, 11)).toBe(Infinity);
    expect(rowCap({ type: "bar", x: "неделя", y: ["сумма"] }, cols, 11)).toBe(11);
    expect(rowCap({ type: "line", x: "неделя", y: ["сумма"], limit: 5 }, cols, 11)).toBe(5);
  });
});

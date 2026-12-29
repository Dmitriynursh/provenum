// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { readEnv } from "../screens/External";
import { answerText } from "./answerText";
import { KEYS } from "./keys";
import { slashAt, slashFind, slashList } from "./slash";
import { MAX_TABS, closeTab, openTab, pruneTabs, resetTabs, stepTab, tabsOf } from "./tabs";
import { t } from "../i18n";

const A = (id: string) => ({ kind: "analysis" as const, id }), D = (id: string) => ({ kind: "dashboard" as const, id });

describe("вкладки", () => {
  beforeEach(resetTabs);
  it("повторное открытие не дублирует; у каждого проекта свои; лишней уходит самая давняя", () => {
    openTab("P", A("1")); openTab("P", D("1")); openTab("P", A("1")); openTab("Q", A("9"));
    expect(tabsOf("P")).toEqual([A("1"), D("1")]);
    expect(tabsOf("Q")).toEqual([A("9")]);
    for (let i = 2; i < MAX_TABS + 2; i++) openTab("P", A(`${i}`));
    expect(tabsOf("P")).toHaveLength(MAX_TABS);
    expect(tabsOf("P")).not.toContainEqual(A("1"));
  });
  it("закрытие отдаёт соседнюю, удалённые уходят, переход идёт по кругу", () => {
    ["1", "2", "3"].forEach((x) => openTab("P", A(x)));
    expect(stepTab(tabsOf("P"), A("3"), 1)).toEqual(A("1"));
    expect(stepTab(tabsOf("P"), A("1"), -1)).toEqual(A("3"));
    expect(stepTab([], null, 1)).toBeNull();
    expect(closeTab("P", A("2"))).toEqual(A("3"));
    expect(closeTab("P", A("3"))).toEqual(A("1"));
    pruneTabs("P", () => false);
    expect(tabsOf("P")).toEqual([]);
  });
});

describe("команды через /", () => {
  it("только в самом начале поля и без пробелов: путь и дробь командой не считаются", () => {
    expect(slashAt("/")).toBe("");
    expect(slashAt("/сра")).toBe("сра");
    for (const x of ["10/2", " /ср", "/home/x", "/сравнить итоги", ""]) expect(slashAt(x)).toBeNull();
  });
  it("ищется по началу названия; на дашборде своё начало списка", () => {
    expect(slashFind(slashList(false), "сра").map((x) => x.id)).toEqual(["compare"]);
    expect(slashList(true)[0]!.id).toBe("build");
    expect(slashFind(slashList(false), "ыыы")).toEqual([]);
  });
});

it("скопированный ответ: на месте ссылок числа, потерянная ссылка не выдаётся за число", () => {
  const s = answerText({ text: "Итог {{n1}}, доля {{n2}}.", refs: { n1: { result: "r", column: "c", key: {}, display: "1 250" } }, assumptions: ["по дате оплаты"], notDone: [] });
  expect(s).toContain("Итог 1 250, доля");
  expect(s).toContain(t("ref.missing"));
  expect(s).toContain("по дате оплаты");
  expect(s).not.toContain("{{");
});

it("переменные внешней программы: пустое значение оставляет сохранённое, знак = внутри значения цел", () => {
  expect(readEnv("A=1\n\n B = x=y \nC=\nD")).toEqual({ A: "1", B: "x=y", C: "", D: "" });
});

it("у каждой клавиши есть описание, сочетания не повторяются", () => {
  expect(new Set(KEYS.map((k) => k.keys)).size).toBe(KEYS.length);
  KEYS.forEach((k) => expect(t(k.what)).not.toBe(k.what));
});

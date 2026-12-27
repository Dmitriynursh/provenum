// @vitest-environment jsdom
// 0.4.1, ОШ-22 и ОШ-23: панель отправляет службе только то, что служба примет; недописанное остаётся в поле с объяснением.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import type { Chart, Compare, ResultColumn } from "../api/types";
import { set } from "../store/store";
import { ChartPanel } from "./ChartPanel";

const cols: ResultColumn[] = [{ name: "м", type: "text", unit: null, hidden: false }, { name: "n", type: "integer", unit: null, hidden: false }];
beforeAll(() => { globalThis.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as never; set({ info: { settings: { language: "ru", theme: "light" } } as never }); });
afterEach(cleanup);

function open(first: Chart) {
  const sent: Chart[] = [], cmp: (Compare | null)[] = [];
  function Host() {
    const [ch, setCh] = useState(first); const [co, setCo] = useState<Compare | null>(null);
    return <ChartPanel scope="tile" heading="Плитка" chart={ch} columns={cols} seriesValues={[]} onChange={(n) => { sent.push(n); setCh(n); }} compare={co} onCompare={(n) => { cmp.push(n); setCo(n); }} />;
  }
  render(<Host />);
  return { sent, cmp };
}
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

describe("панель настройки графика", () => {
  it("границы оси: «-» и «5,» не отправляются, верное отправляется; минимум не больше максимума", () => {
    const { sent } = open({ type: "line", x: "м", y: ["n"], look: { yMin: "0", yMax: "10" } });
    type("Ось Y от", "-"); expect(sent).toHaveLength(0); expect(field("Ось Y от").value).toBe("-"); expect(screen.getByText("Введите число.")).toBeTruthy();
    type("Ось Y от", "-5,"); expect(sent).toHaveLength(0);
    type("Ось Y от", "-5,5"); expect(sent.at(-1)!.look!.yMin).toBe("-5.5");
    type("Ось Y от", "20"); expect(sent).toHaveLength(1); expect(field("Ось Y от").value).toBe("20");
    type("Ось Y до", "30"); // граница перестала мешать: введённое раньше отправляется само
    expect(sent.at(-1)!.look).toEqual({ yMin: "20", yMax: "30" });
    for (const s of sent) expect(Number(s.look!.yMin)).toBeLessThan(Number(s.look!.yMax));
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    expect(field("Ось Y от").value).toBe("-5.5");
  });
  it("цель и правило «между»: ни одного неполного сохранения", () => {
    const { sent } = open({ type: "number", y: ["n"] });
    type("Цель", "1 000"); expect(sent.at(-1)!.look!.goal).toEqual({ value: "1000" });
    fireEvent.click(screen.getByRole("button", { name: /Правило раскраски/ }));
    type("Значение", "7"); type("Условие", "between");
    expect(sent.at(-1)!.look!.rules![0]).toMatchObject({ op: "between", value: "7", to: "7" });
    type("До", ""); type("До", "3"); type("До", "9"); type("Значение", "12"); type("Условие", "gt");
    for (const s of sent) for (const r of s.look?.rules ?? []) { expect(r.value).toMatch(/^\d+$/); if (r.op === "between") expect(Number(r.to)).toBeGreaterThanOrEqual(Number(r.value)); else expect("to" in r).toBe(false); }
  });
  it("«план»: пока числа нет, сохранять нечего", () => {
    const { cmp } = open({ type: "number", y: ["n"] });
    type("Сравнить с", "plan"); expect(cmp).toHaveLength(0);
    const plan = screen.getByLabelText("План", { selector: "input" }); 
    fireEvent.change(plan, { target: { value: "1," } }); expect(cmp).toHaveLength(0);
    fireEvent.change(plan, { target: { value: "1,5" } }); expect(cmp).toEqual([{ with: "plan", plan: { value: "1.5" } }]);
  });
  it("выключенные «горизонтальные столбцы» запоминаются", () => {
    const { sent } = open({ type: "bar", x: "м", y: ["n"] });
    fireEvent.click(screen.getByRole("checkbox", { name: /оризонтальн/ }));
    expect(sent.at(-1)!.look).toEqual({ horizontal: false });
    expect((screen.getByRole("checkbox", { name: /оризонтальн/ }) as HTMLInputElement).checked).toBe(false);
  });
});

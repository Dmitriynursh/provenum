// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Param } from "../api/types";
import { setLang } from "../i18n";

vi.mock("../api/client", () => ({ call: vi.fn(async () => ({ today: "2026-12-27", presets: [{ id: "prev_month", start: "2026-11-01", end: "2026-12-01" }] })) }));
import { ParamMenu } from "./ParamMenu";

afterEach(cleanup);
const period: Param[] = [{ name: "period", type: "date_range", value: { start: "2026-01-01", end: "2026-02-01" } } as Param];
const pick = async (remember: boolean) => {
  setLang("ru");
  let got = period;
  render(<ParamMenu params={period} dataUntil={null} project="p" remember={remember} onChange={(fn) => { got = fn(period); }} />);
  fireEvent.click(screen.getByRole("button", { name: /Параметры/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Прошлый месяц" }));
  return got[0]!.value;
};

it("в анализе быстрый период подставляет только даты: подпись «Прошлый месяц» там не пересчитывается", async () => {
  expect(await pick(false)).toEqual({ start: "2026-11-01", end: "2026-12-01" });
});
it("на дашборде быстрый период запоминается", async () => {
  expect(await pick(true)).toEqual({ start: "2026-11-01", end: "2026-12-01", preset: "prev_month" });
});

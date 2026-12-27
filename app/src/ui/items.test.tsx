// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const calls: { method: string; params: any }[] = [];
const proj = (over = {}) => ({ path: "P", name: "n", timezone: "UTC", trusted: true, demo: false, sources: [], questions: 0, canUndo: false, canRedo: false,
  analyses: [{ id: "a1", title: "Поездки", dashboards: ["Главное"] }], dashboards: [{ id: "d1", title: "Дашборд" }, { id: "d2", title: "Главное" }], ...over });
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), call: async (method: string, params: any) => {
  calls.push({ method, params });
  if (method === "dashboard.create") return { id: "d3", title: params.title, params: [], tiles: [] };
  if (method === "analysis.delete") return proj({ analyses: [] });
  return proj();
} }));
import { getState, set } from "../store/store";
import { NewDashboardDialog, PinDialog, useItemMenu } from "./Items";
import { MoreMenu } from "./kit";

beforeEach(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  calls.length = 0; set({ project: proj() as never, route: { name: "analysis", id: "a1" } as never, toasts: [], analyses: {}, dashboards: {} }); });
afterEach(cleanup);

it("новый дашборд: предлагается свободное название, пустое не принимается", async () => {
  const made = vi.fn();
  render(<NewDashboardDialog onClose={() => {}} onMade={made} />);
  const f = screen.getByLabelText("Название") as HTMLInputElement;
  expect(f.value).toBe("Дашборд 2");
  fireEvent.change(f, { target: { value: "  " } });
  expect((screen.getByRole("button", { name: "Создать" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(f, { target: { value: " Продажи " } });
  fireEvent.click(screen.getByRole("button", { name: "Создать" }));
  await waitFor(() => expect(made).toHaveBeenCalledWith("d3"));
  expect(calls[0]!.params.title).toBe("Продажи");
});

it("на дашборд: видно, куда именно; без дашбордов сразу предлагается новый", async () => {
  const pick = vi.fn(async () => true), close = vi.fn();
  render(<PinDialog title="Сумма" onPick={pick} onClose={close} />);
  fireEvent.click(screen.getByRole("button", { name: "Главное" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(pick).toHaveBeenCalledWith("d2");
  cleanup();
  set({ project: proj({ dashboards: [] }) as never });
  render(<PinDialog title="Сумма" onPick={pick} onClose={close} />);
  expect((screen.getByLabelText("Название") as HTMLInputElement).value).toBe("Дашборд");
});

it("удаление анализа: названы дашборды, открытый экран закрывается, есть «Отменить»", async () => {
  function Host() { const m = useItemMenu(); return <><MoreMenu items={m.items({ kind: "analysis", id: "a1", title: "Поездки" })} />{m.dialogs}</>; }
  render(<Host />);
  fireEvent.click(screen.getByRole("button", { name: "Ещё" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Удалить" }));
  expect(screen.getByRole("dialog").textContent).toContain("«Главное»");
  fireEvent.click(screen.getByRole("button", { name: "Удалить" }));
  await waitFor(() => expect(getState().route.name).toBe("home"));
  expect(calls.map((c) => c.method)).toContain("analysis.delete");
  expect(getState().toasts.at(-1)?.action?.label).toBe("Отменить");
});

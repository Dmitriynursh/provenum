// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Turn } from "../api/types";
import { getState, set } from "../store/store";

const calls: { method: string; params: Record<string, unknown> }[] = [];
let saveTo: string | null = "C:\\r\\отчёт.txt";
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [],
    pickSave: async () => saveTo,
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "diag.report") return { text: "версия 0.3.0\ncmd table.list ms 96", suggestedName: "provenum-report" };
      if (method === "diag.save") return { path: String(params.path) };
      if (method === "analysis.get") return {};
      return {};
    },
  };
});

const turn = (over: Partial<Turn> = {}): Turn => ({
  id: "t1", text: "Какие данные есть?", mode: "ask", startedAt: "2026-12-27T10:00:00Z", status: "answered", plan: [], activity: [], question: null, edits: [],
  answer: { text: "В источнике есть таблицы: orders, items.", refs: {}, assumptions: [], notDone: [] }, reason: "", usage: { steps: 0, inputTokens: 0, cachedTokens: 0, outputTokens: 0, money: "0.00", currency: "USD", seconds: 0 }, ...over,
});

beforeEach(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  calls.length = 0; saveTo = "C:\\r\\отчёт.txt";
  set({ project: { path: "P", name: "n", timezone: "UTC", trusted: true, demo: false, sources: [], analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false } as never, toasts: [], info: { version: "0.3.0", settings: { language: "ru", theme: "light" }, projects: [], model: { configured: true, provider: "anthropic", model: "m", baseUrl: null, hasKey: true, tested: true, missing: [], turnLimit: "0.50", monthLimit: "10", monthSpent: "0", price: null } } as never });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("ответ о составе данных", () => {
  it("catalogOnly: спокойная пометка, что данные не читались; без него пометки нет", async () => {
    const { ChatPanel } = await import("./Chat");
    set({ analyses: { a1: { id: "a1", title: "x", params: [], steps: [], state: "not_checked", stale: false, conversation: [turn({ answer: { text: "В источнике есть таблицы: orders, items.", refs: {}, assumptions: [], notDone: [], catalogOnly: true } })] } } });
    render(<ChatPanel analysisId="a1" />);
    expect(screen.getByText("Ответ по описаниям таблиц, сами данные не читались.")).toBeTruthy();
    cleanup();
    set({ analyses: { a1: { id: "a1", title: "x", params: [], steps: [], state: "not_checked", stale: false, conversation: [turn()] } } });
    render(<ChatPanel analysisId="a1" />);
    expect(screen.queryByText(/сами данные не читались/)).toBeNull();
  });
  it("таблицы вопроса видны в разговоре", async () => {
    const { ChatPanel } = await import("./Chat");
    set({ analyses: { a1: { id: "a1", title: "x", params: [], steps: [], state: "not_checked", stale: false, conversation: [turn({ tables: [{ source: "s1", name: "sales.orders" }] })] } } });
    render(<ChatPanel analysisId="a1" />);
    expect(screen.getByText("Данные: sales.orders")).toBeTruthy();
  });
});

describe("«Настройки» → «Помощь»: отчёт", () => {
  it("«Показать отчёт» показывает текст, «Сохранить отчёт…» спрашивает место и сохраняет; рядом сказано, что ничего не отправляется", async () => {
    const { SettingsScreen } = await import("./Settings");
    render(<SettingsScreen />);
    expect(screen.getByText(/Программа никуда его не отправляет/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Показать отчёт" }));
    expect(await screen.findByText(/cmd table\.list ms 96/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Закрыть" }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить отчёт…" }));
    await waitFor(() => expect(calls.find((c) => c.method === "diag.save")?.params).toMatchObject({ path: "C:\\r\\отчёт.txt" }));
    await waitFor(() => expect(getState().toasts.at(-1)?.text).toContain("Отчёт сохранён"));
  });
  it("диалог сохранения отменён — ничего не пишется", async () => {
    saveTo = null;
    const { SettingsScreen } = await import("./Settings");
    render(<SettingsScreen />);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить отчёт…" }));
    await waitFor(() => expect(calls.some((c) => c.method === "diag.report")).toBe(true));
    await new Promise((r) => setTimeout(r, 30));
    expect(calls.some((c) => c.method === "diag.save")).toBe(false);
  });
});

describe("падение экрана попадает в журнал без текста ошибки", () => {
  it("в diag.client уходят только класс ошибки и место", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const { Boundary } = await import("../ui/Boundary");
    const Bomb = (): never => { throw new TypeError("Таблица «Зарплаты» пуста, сумма 1 234,50"); };
    render(<Boundary kind="screen"><Bomb /></Boundary>);
    const rep = await waitFor(() => { const c = calls.find((x) => x.method === "diag.client"); expect(c).toBeTruthy(); return c!; });
    expect(rep.params).toMatchObject({ kind: "screen", name: "TypeError" });
    expect(JSON.stringify(rep.params)).not.toMatch(/Зарплат|1 234|пуста/);
    expect(String(rep.params.where)).toMatch(/^screen:/);
  });
});

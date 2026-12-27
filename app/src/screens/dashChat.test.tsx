// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Board, Tile, Turn } from "../api/types";
import { en } from "../i18n/en";
import { ru } from "../i18n/ru";
import { getState, set } from "../store/store";

const calls: { method: string; params: Record<string, unknown> }[] = [];
let failStart = false;
const turn = (over: Partial<Turn> = {}): Turn => ({ id: "turn1", text: "Собери", mode: "work", startedAt: "2026-12-27T10:00:00Z", status: "running", plan: [], activity: [], question: null, edits: [], answer: null, reason: "", dashboard: "d1", usage: { steps: 0, inputTokens: 0, cachedTokens: 0, outputTokens: 0, money: "0", currency: "USD", seconds: 0 }, ...over });
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "t" }), restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [], onEvent: () => () => {},
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "agent.start") { if (failStart) throw { code: "agent_busy", message: "занято" }; return turn({ text: String(params.text) }); }
      if (method === "agent.decide") return turn({ status: "running", boards: [{ ...board, state: params.accept ? "applied" : "declined" }] });
      if (method === "agent.undo") return { turn: turn({ status: "answered", boards: [{ ...board, state: "undone", kept: ["Моя"] }] }), dashboard: {} };
      if (method === "agent.turns") return [];
      if (method === "project.get") return getState().project;
      if (method === "dashboard.get") return { id: "d1", tiles: [], params: [] };
      return {};
    },
  };
});
const { DashChat, DashStart, loadDashTurns } = await import("./DashChat");
const { startTalk, rememberTalk } = await import("../lib/dashTalk");

const board: Board = { id: "b1", state: "proposed", items: [{ id: "c1", op: "add_tile", title: "Выручка", type: "number", detail: "сумма · sales" }, { id: "c2", op: "add_page", title: "Товары" }, { id: "c3", op: "change_tile", tile: "t1", title: "Топ", type: "bar", was: { type: "pie", title: "Старое" } }] };
const tile = { id: "t1", title: "Топ", kind: undefined } as unknown as Tile;
const put = (...turns: Turn[]) => set({ chats: { "P|d1": turns } });
const last = (m: string) => calls.filter((c) => c.method === m).at(-1)?.params;

beforeEach(() => {
  calls.length = 0; failStart = false; localStorage.clear();
  set({ chats: {}, project: { path: "P", name: "П", sources: [{ id: "s1", level: 2 }], analyses: [], dashboards: [] } as never, info: { model: { configured: true } } as never });
});
afterEach(cleanup);
const type = (text: string) => { const el = screen.getByRole("textbox"); fireEvent.change(el, { target: { value: text } }); fireEvent.keyDown(el, { key: "Enter" }); };

describe("чат дашборда", () => {
  it("без модели предлагает подключить и ничего не шлёт", () => {
    set({ info: { model: { configured: false } } as never });
    render(<DashStart dash="d1" onSent={() => {}} />);
    expect(screen.queryByRole("textbox")).toBeNull();
    screen.getByRole("button", { name: ru["model.connect"] as string });
  });
  it("пустой дашборд: пример подставляется в поле, описание уходит с дашбордом", async () => {
    const sent = vi.fn();
    render(<DashStart dash="d1" onSent={sent} />);
    fireEvent.click(screen.getByRole("button", { name: ru["dc.try.1"] as string }));
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe(ru["dc.try.1"]);
    type("Выручка по месяцам");
    await waitFor(() => expect(sent).toHaveBeenCalled());
    expect(last("agent.start")).toMatchObject({ dashboard: "d1", text: "Выручка по месяцам", mode: "work", attach: [] });
    expect(last("agent.start")).not.toHaveProperty("analysis");
    expect(getState().chats["P|d1"]).toHaveLength(1);
  });
  it("не отправилось — текст возвращается в поле", async () => {
    failStart = true;
    render(<DashChat dash="d1" tiles={[]} onShow={() => {}} />);
    type("Не потеряй меня");
    await waitFor(() => expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("Не потеряй меня"));
    type("");
  });
  it("выделенная плитка уходит вместе с просьбой", async () => {
    render(<DashChat dash="d1" tiles={[tile]} tile={tile} bare onShow={() => {}} />);
    screen.getByText("Про плитку «Топ»");
    type("сделай столбцами");
    await waitFor(() => expect(last("agent.start")).toMatchObject({ attach: [{ kind: "tile", id: "t1" }] }));
  });
  it("список изменений: снятая строка не применяется, страница без галочки, видно «было»", async () => {
    put(turn({ status: "waiting", boards: [board] }));
    render(<DashChat dash="d1" tiles={[tile]} onShow={() => {}} />);
    const card = screen.getByRole("group", { name: ru["dc.board.ask"] as string });
    const boxes = within(card).getAllByRole("checkbox");
    expect(boxes).toHaveLength(2);
    expect(card.textContent).toContain("было: «Старое» · Круг");
    fireEvent.click(boxes[1]!);
    fireEvent.click(within(card).getByRole("button", { name: ru["dc.apply"] as string }));
    await waitFor(() => expect(last("agent.decide")).toMatchObject({ turn: "turn1", accept: true, skip: ["c3"] }));
  });
  it("всё снято — применять нечего; текст при ожидании — это поправка, а не новый вопрос", async () => {
    put(turn({ status: "waiting", boards: [board] }));
    render(<DashChat dash="d1" tiles={[tile]} onShow={() => {}} />);
    screen.getAllByRole("checkbox").forEach((b) => fireEvent.click(b));
    expect((screen.getByRole("button", { name: ru["dc.apply"] as string }) as HTMLButtonElement).disabled).toBe(true);
    type("только выручку");
    await waitFor(() => expect(last("agent.decide")).toMatchObject({ accept: false, text: "только выручку" }));
    expect(last("agent.start")).toBeUndefined();
  });
  it("отмена ответа: кнопка есть только у готового хода, оставленное названо", async () => {
    const done = { ...board, state: "applied" as const };
    const show = vi.fn();
    put(turn({ status: "running", boards: [done] }));
    const r = render(<DashChat dash="d1" tiles={[tile]} onShow={show} />);
    expect(screen.queryByRole("button", { name: ru["dc.undo"] as string })).toBeNull();
    put(turn({ status: "answered", boards: [done] }));
    r.rerender(<DashChat dash="d1" tiles={[tile]} onShow={show} />);
    fireEvent.click(screen.getByRole("button", { name: /Топ/ }));
    expect(show).toHaveBeenCalledWith("t1");
    fireEvent.click(screen.getByRole("button", { name: ru["dc.undo"] as string }));
    await waitFor(() => screen.getByText(/вы это потом меняли: «Моя»/));
    expect(last("agent.undo")).toMatchObject({ dashboard: "d1", turn: "turn1" });
  });
  it("чтение разговора не затирает более свежий ход из события", async () => {
    put(turn({ status: "answered" }));
    await loadDashTurns("P", "d1");
    expect(getState().chats["P|d1"]?.[0]?.status).toBe("answered");
  });
  it("панель открыта сама только на широком экране, выбор человека запоминается", () => {
    expect([startTalk(1366, true), startTalk(1920, true), startTalk(1920, false)]).toEqual([false, true, false]);
    rememberTalk(true);
    expect(startTalk(1366, true)).toBe(true);
  });
  it("все тексты чата есть на двух языках", () => {
    const keys = Object.keys(ru).filter((k) => k.startsWith("dc."));
    expect(keys.length).toBeGreaterThan(35);
    for (const k of keys) expect(/[а-яё]/i.test(JSON.stringify((en as Record<string, unknown>)[k])), k).toBe(false);
  });
});

// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Source, TableCard } from "../api/types";
import { getState, set } from "../store/store";

const calls: { method: string; params: Record<string, unknown> }[] = [];
/** Ответы table.list по запросу: можно придержать и выдать позже, чтобы проверить отбрасывание устаревших. */
let listing: (search: string) => Promise<{ tables: TableCard[]; problems: unknown[] }> | { tables: TableCard[]; problems: unknown[] } = () => ({ tables: [], problems: [] });
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [], onEvent: () => () => {},
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "table.list") return listing(String(params.search ?? ""));
      if (method === "source.grant") return { sql: "GRANT USAGE ON SCHEMA hr TO ro;", schemas: ["hr"] };
      if (method === "source.update") return {};
      if (method === "project.get") return structuredClone(getState().project);
      return {};
    },
  };
});

const card = (name: string, over: Partial<TableCard> = {}): TableCard => ({ name, source: "s1", rows: 100, comment: "", selected: true, access: true, learned: "no", columns: 3, ...over });
const src = (id: string, name: string, over: Partial<Source> = {}): Source => ({ id, name, kind: "postgres", status: "ready", statusText: "", level: 2, tables: 3, hidden: [], dataUntil: null, limits: { seconds: 60, rows: 1000 }, readOnly: "yes", warnings: [], favorites: [], ...over });
const project = (sources: Source[]) => ({ path: "P", name: "Проект", timezone: "UTC", trusted: true, demo: false, sources, analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false });

const BASE = [card("sales.orders", { comment: "Заказы" }), card("sales.items"), card("hr.salaries", { access: false }), card("ref.branches", { source: "s2" })];
beforeEach(() => {
  // jsdom не умеет открывать <dialog> как модальное окно
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  calls.length = 0;
  listing = () => ({ tables: BASE, problems: [] });
  set({ project: project([src("s1", "Склад", { access: { readable: 2, total: 3 } }), src("s2", "Архив")]) as never, route: { name: "home" }, ask: null, toasts: [] });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const mount = async (props: Partial<React.ComponentProps<typeof import("./Composer").Composer>> = {}) => {
  const { Composer } = await import("./Composer");
  const onSend = vi.fn();
  render(<Composer id="home" placeholder="Вопрос" onSend={onSend} {...props} />);
  return onSend;
};
const openList = async () => { fireEvent.click(screen.getByRole("button", { name: /^Данные/ })); await screen.findByRole("listbox"); };

describe("кнопка «Данные»: список таблиц", () => {
  it("без выбора сказано «Весь источник»; выбор ставит плашку, она снимается крестиком", async () => {
    await mount();
    expect(screen.getByText("Весь источник")).toBeTruthy();
    await openList();
    fireEvent.click(await screen.findByRole("option", { name: /sales\.orders/ }));
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.orders");
    expect(screen.queryByText("Весь источник")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Убрать «sales.orders»" }));
    expect(screen.getByText("Весь источник")).toBeTruthy();
  });
  it("выбор уходит вместе с вопросом", async () => {
    const onSend = await mount();
    await openList();
    fireEvent.click(await screen.findByRole("option", { name: /sales\.orders/ }));
    fireEvent.click(screen.getByRole("option", { name: /sales\.items/ }));
    fireEvent.change(screen.getByLabelText("Вопрос"), { target: { value: "Сколько?" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    expect(onSend).toHaveBeenCalledWith("Сколько?", expect.any(String), [{ source: "s1", name: "sales.orders" }, { source: "s1", name: "sales.items" }]);
  });
  it("поиск идёт на службе, устаревший ответ не затирает новый", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const gates: Record<string, (v: { tables: TableCard[]; problems: unknown[] }) => void> = {};
    listing = (q) => (q === "" ? { tables: BASE, problems: [] } : new Promise((ok) => { gates[q] = ok; }));
    await mount();
    await openList();
    const input = screen.getByRole("combobox", { name: "Найти таблицу, описание или колонку" });
    fireEvent.change(input, { target: { value: "ord" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    fireEvent.change(input, { target: { value: "item" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(calls.filter((c) => c.method === "table.list").map((c) => c.params.search)).toEqual([undefined, "ord", "item"]);
    await act(async () => { gates["item"]!({ tables: [card("sales.items")], problems: [] }); });
    await act(async () => { gates["ord"]!({ tables: [card("sales.orders")], problems: [] }); }); // пришёл позже, но он старый
    expect(screen.queryByRole("option", { name: /sales\.orders/ })).toBeNull();
    expect(screen.getByRole("option", { name: /sales\.items/ })).toBeTruthy();
    vi.useRealTimers();
  });
  it("нет доступа: видно, отметить нельзя; «Как получить доступ» показывает текст с кнопкой «Скопировать»", async () => {
    const write = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    await mount();
    await openList();
    const row = await screen.findByRole("option", { name: /hr\.salaries/ });
    expect(row.getAttribute("aria-disabled")).toBe("true");
    expect(within(row).queryByText("Нет доступа")).toBeTruthy();
    fireEvent.click(row);
    expect(row.getAttribute("aria-selected")).toBe("false");
    expect(screen.getByText(/Можно читать 2 из 3/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Как получить доступ" }));
    expect(await screen.findByText(/GRANT USAGE ON SCHEMA hr/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Скопировать" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith("GRANT USAGE ON SCHEMA hr TO ro;"));
    expect(calls.find((c) => c.method === "source.grant")!.params).toMatchObject({ project: "P", source: "s1" });
  });
  it("таблицы другого источника смешать нельзя: в списке сказано, почему, и отметить их нельзя", async () => {
    await mount();
    await openList();
    fireEvent.click(await screen.findByRole("option", { name: /sales\.orders/ }));
    const other = screen.getByRole("option", { name: /ref\.branches/ });
    expect(other.getAttribute("aria-disabled")).toBe("true");
    expect(within(other).getByText("Другой источник")).toBeTruthy();
    expect(screen.getByText(/Таблицы одного вопроса берутся из одного источника: сейчас это «Склад»/)).toBeTruthy();
    fireEvent.click(other);
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).not.toContain("ref.branches");
  });
  it("звезда: избранное хранится в источнике", async () => {
    await mount();
    await openList();
    fireEvent.click(await screen.findByRole("button", { name: "В избранное: sales.orders" }));
    await waitFor(() => expect(calls.find((c) => c.method === "source.update")?.params).toMatchObject({ project: "P", source: "s1", favorites: ["sales.orders"] }));
  });
  it("Esc закрывает список, фокус возвращается на кнопку «Данные»", async () => {
    await mount();
    await openList();
    const input = screen.getByRole("combobox", { name: "Найти таблицу, описание или колонку" });
    fireEvent.keyDown(input, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Данные/ }));
  });
  it("клавиатура: стрелка вниз и Enter отмечают таблицу", async () => {
    await mount();
    await openList();
    const input = screen.getByRole("combobox", { name: "Найти таблицу, описание или колонку" });
    await screen.findByRole("option", { name: /sales\.orders/ });
    fireEvent.keyDown(input, { key: "ArrowDown" }); // первая строка в списке закрыта (hr.salaries): Enter на ней ничего не отмечает
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.queryByRole("list", { name: "Выбранные таблицы" })).toBeNull();
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.");
  });
});

describe("@ в тексте", () => {
  const type = (value: string) => { const ta = screen.getByLabelText("Вопрос") as HTMLTextAreaElement; ta.focus(); fireEvent.change(ta, { target: { value, selectionStart: value.length, selectionEnd: value.length } }); ta.setSelectionRange(value.length, value.length); fireEvent.select(ta); return ta; };
  it("@ открывает ту же подсказку, Enter добавляет плашку, в тексте остаётся имя", async () => {
    await mount();
    type("Сколько в @sal");
    await screen.findByRole("listbox", { name: "Таблицы по @" });
    const ta = screen.getByLabelText("Вопрос") as HTMLTextAreaElement;
    await screen.findByRole("option", { name: /sales\.orders/ });
    fireEvent.keyDown(ta, { key: "Enter" });
    await waitFor(() => expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.orders"));
    expect(ta.value).toBe("Сколько в sales.orders ");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(calls.filter((c) => c.method === "table.list").some((c) => c.params.search === "sal")).toBe(true);
  });
  it("почта вида a@b подсказку не открывает", async () => {
    await mount();
    type("напишите на ivan@example.com");
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(calls.some((c) => c.method === "table.list")).toBe(false);
  });
  it("Esc закрывает подсказку, текст остаётся; стрелка вниз меняет строку", async () => {
    await mount();
    const ta = type("@");
    await screen.findByRole("option", { name: /sales\.orders/ });
    fireEvent.keyDown(ta, { key: "ArrowDown" });
    fireEvent.keyDown(ta, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    expect(ta.value).toBe("@");
  });
});

describe("пока агент работает", () => {
  it("выбор менять нельзя: кнопка закрыта, плашки без крестиков, они общие для хода", async () => {
    await mount({ running: true, lockedTables: [{ source: "s1", name: "sales.orders" }] });
    const btn = screen.getByRole("button", { name: /^Данные/ }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toMatch(/выбор менять нельзя/);
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.orders");
    expect(screen.queryByRole("button", { name: /^Убрать/ })).toBeNull();
  });
  it("в разговоре выбор начинается с таблиц последнего хода", async () => {
    await mount({ id: "chat", tables: [{ source: "s1", name: "sales.items" }] });
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.items");
  });
  it("«Спросить» с экрана источников: начало открывается с выбранной таблицей, курсор в поле", async () => {
    set({ ask: [{ source: "s1", name: "sales.orders" }] });
    await mount();
    expect(screen.getByRole("list", { name: "Выбранные таблицы" }).textContent).toContain("sales.orders");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Вопрос")));
    expect(getState().ask).toBeNull();
  });
});

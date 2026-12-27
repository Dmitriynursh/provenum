// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Source, TableInfo } from "../api/types";
import { set } from "../store/store";

const events: ((e: unknown) => void)[] = [];
const calls: { method: string; params: Record<string, unknown> }[] = [];
let tables: TableInfo[] = [];
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [],
    onEvent: (cb: (e: unknown) => void) => { events.push(cb); return () => { events.splice(events.indexOf(cb), 1); }; },
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "app.info") return { version: "t", settings: { language: "ru", theme: "light" }, projects: [], model: {} };
      if (method === "source.tables") return structuredClone(tables);
      if (method === "source.preview") return { schema: "orders: id", result: null };
      if (method === "knowledge.scan") return { job: "j1" };
      if (method === "project.get") return { ...project };
      return {};
    },
  };
});
const emit = (e: unknown) => act(() => { [...events].forEach((f) => f(e)); });

const source: Source = { id: "s1", name: "stock", kind: "postgres", status: "ready", statusText: "Только чтение", level: 2, tables: 3, hidden: [], dataUntil: null, limits: { seconds: 60, rows: 1000 }, readOnly: "yes", warnings: [], favorites: [], pg: { host: "h", port: 5432, database: "d", user: "u", ssl: "prefer" } };
const project = { path: "P", name: "Проект", timezone: "UTC", trusted: true, demo: false, sources: [source], analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false };
const col = (name: string, type: string, typeName?: string) => ({ name, type: type as never, ...(typeName ? { typeName } : {}), unit: null, hidden: false, note: "", sample: null });
const tb = (name: string, over: Partial<TableInfo> = {}): TableInfo => ({ name, source: "s1", access: true, rows: 100, selected: true, comment: "", learned: "no", columns: [col("id", "other", "bigint"), col("amount", "other", "numeric(12,2)")], ...over });

beforeEach(() => {
  calls.length = 0;
  set({ project: project as never, route: { name: "sources" }, jobs: {}, toasts: [], demoJob: null });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const openScreen = async () => {
  await (await import("../store/actions")).boot(); // подписка на события службы, как в программе
  set({ project: project as never, route: { name: "sources" }, phase: "ready" });
  const { Sources } = await import("./Sources");
  render(<Sources />);
  await waitFor(() => expect(calls.some((c) => c.method === "source.tables")).toBe(true));
};

describe("«Источники»: состояние изучения таблиц", () => {
  it("типы колонок словами базы не роняют экран: «Другое», название из базы в подсказке", async () => {
    tables = [tb("orders", { learned: "yes", learnedAt: "2026-12-20T10:00:00Z" })];
    await openScreen();
    const cells = await screen.findAllByText("Другое");
    expect(cells).toHaveLength(2);
    expect(cells[0]!.getAttribute("title")).toBe("bigint");
    expect(cells[1]!.getAttribute("title")).toBe("numeric(12,2)");
  });
  it("«ещё не изучена» с кнопкой, «изучена» без кнопки, «не полностью» с причинами и «Повторить»", async () => {
    tables = [
      tb("a_new"),
      tb("b_done", { learned: "yes", learnedAt: "2026-12-20T10:00:00Z" }),
      tb("c_part", { learned: "partial", skipped: ["Связи не проверены: запрос не уложился в предел времени"] }),
    ];
    await openScreen();
    expect(await screen.findByText("ещё не изучена")).toBeTruthy();
    expect(screen.getByText(/^изучена (?!не)/)).toBeTruthy();
    expect(screen.getByText("изучена не полностью")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Изучить сейчас" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Повторить" })).toHaveLength(1);
    // причины раскрываются в самой таблице
    fireEvent.click(screen.getByText("c_part"));
    expect(await screen.findByText("Что не получилось")).toBeTruthy();
    expect(screen.getByText(/не уложился в предел времени/)).toBeTruthy();
  });
  it("«Изучить сейчас» зовёт изучение одной таблицы, показывает ход и после конца перечитывает таблицы", async () => {
    tables = [tb("a_new"), tb("b_new")];
    await openScreen();
    const btn = (await screen.findAllByRole("button", { name: "Изучить сейчас" }))[0]!;
    const before = calls.filter((c) => c.method === "source.tables").length;
    await act(async () => { fireEvent.click(btn); });
    const scan = calls.find((c) => c.method === "knowledge.scan")!;
    expect(scan.params).toMatchObject({ project: "P", source: "s1", tables: ["a_new"] });
    // ход: текст из job.progress виден под таблицей
    await emit({ type: "job.progress", job: "j1", done: 0, total: 1, text: "Изучаю таблицу a_new" });
    expect(await screen.findByText("Изучаю таблицу a_new")).toBeTruthy();
    tables = [tb("a_new", { learned: "yes", learnedAt: "2026-12-26T10:00:00Z" }), tb("b_new")];
    await emit({ type: "job.done", job: "j1" });
    await waitFor(() => expect(calls.filter((c) => c.method === "source.tables").length).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByText("Изучаю таблицу a_new")).toBeNull());
    expect(screen.getAllByRole("button", { name: "Изучить сейчас" })).toHaveLength(1);
  });
  it("событие knowledge.changed обновляет состояния", async () => {
    tables = [tb("a_new")];
    await openScreen();
    expect(await screen.findByText("ещё не изучена")).toBeTruthy();
    tables = [tb("a_new", { learned: "yes", learnedAt: "2026-12-26T10:00:00Z" })];
    await emit({ type: "knowledge.changed", project: "P", source: "s1" });
    await waitFor(() => expect(screen.queryByText("ещё не изучена")).toBeNull());
    expect(screen.getByText(/^изучена (?!не)/)).toBeTruthy();
  });
  it("«Изучить заново» есть только если есть изученные таблицы", async () => {
    tables = [tb("a_new"), tb("b_new")];
    await openScreen();
    await screen.findAllByText("ещё не изучена");
    expect(screen.queryByRole("button", { name: /Изучить заново/ })).toBeNull();
    cleanup();
    tables = [tb("a_new", { learned: "yes", learnedAt: "2026-12-26T10:00:00Z" })];
    await openScreen();
    expect(await screen.findByRole("button", { name: /Изучить заново/ })).toBeTruthy();
  });
  it("невыбранные таблицы лежат отдельной свёрнутой группой внизу и не читаются как свои", async () => {
    tables = [tb("a_new"), tb("x_off", { selected: false }), tb("y_off", { selected: false })];
    await openScreen();
    await screen.findByText("ещё не изучена");
    const group = screen.getByText("Не подключены: 2 таблицы").closest("details")!;
    expect(group.open).toBe(false);
    expect(screen.queryByText("x_off")).toBeNull(); // содержимое закрытой группы не рисуется
    expect(screen.getAllByRole("button", { name: "Изучить сейчас" })).toHaveLength(1);
    fireEvent.click(within(group).getByText("Не подключены: 2 таблицы"));
    expect(await screen.findByText("x_off")).toBeTruthy();
  });
});

describe("«Источники»: 500 таблиц", () => {
  it("закрытые таблицы не рисуют колонок; поиск есть, если таблиц больше 10, и находит нужную", async () => {
    tables = Array.from({ length: 500 }, (_, i) => tb(`public.t_${String(i).padStart(3, "0")}`, { comment: i === 321 ? "Платежи" : "" }));
    await openScreen();
    await screen.findByLabelText("Найти таблицу");
    expect(document.querySelectorAll("details.st")).toHaveLength(300); // рисуется первая страница, остальное по кнопке
    fireEvent.click(screen.getByRole("button", { name: "Показать ещё 200" }));
    expect(document.querySelectorAll("details.st")).toHaveLength(500);
    // содержимое рисует только раскрытая таблица (первая): одна таблица колонок на весь список
    expect(document.querySelectorAll("table")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Найти таблицу"), { target: { value: "платеж" } });
    expect(await screen.findByText("public.t_321")).toBeTruthy();
    expect(document.querySelectorAll("details.st")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Найти таблицу"), { target: { value: "нет такой" } });
    expect(await screen.findByText("Такой таблицы нет")).toBeTruthy();
  });
  it("до 10 таблиц поиска нет", async () => {
    tables = Array.from({ length: 10 }, (_, i) => tb(`t${i}`));
    await openScreen();
    await screen.findAllByText("ещё не изучена");
    expect(screen.queryByLabelText("Найти таблицу")).toBeNull();
  });
});

// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModelStatus, Turn } from "../api/types";
import { getState, set } from "../store/store";

const calls: [string, Record<string, unknown>][] = [];
const answers: Record<string, unknown> = {};
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, onFileDrop: () => () => {}, pickFiles: async () => [], notify: () => {}, pickSave: async () => null,
    toRpcError: (e: unknown) => e as never,
    call: async (method: string, p: Record<string, unknown>) => { calls.push([method, p]); const a = answers[method]; if (a instanceof Error) throw a; return a ?? {}; },
  };
});

const price = { input: "3.00", cached: "0.30", output: "15.00" };
const model: ModelStatus = {
  configured: true, provider: "anthropic", model: "m-1", baseUrl: null, hasKey: true, tested: true, missing: [], turnLimit: "0.50", monthLimit: "20.00", monthSpent: "1.00", price,
  connections: [
    { id: "a", kind: "anthropic", name: "", baseUrl: null, hasKey: true, models: [{ id: "m-1", price, ownPrice: false, tested: true, missing: [] }, { id: "m-2", price: null, ownPrice: false, tested: false, missing: ["price"] }] },
    { id: "b", kind: "local", name: "Мой сервер", baseUrl: "http://127.0.0.1:11434/v1", hasKey: false, models: [{ id: "small", price: { input: "0", cached: "0", output: "0" }, ownPrice: false, tested: false, missing: [] }] },
  ], active: { connection: "a", model: "m-1" },
};
const turn = (x: Partial<Turn>): Turn => ({ id: "t1", text: "Сколько всего?", mode: "ask", startedAt: "2026-12-29T10:00:00Z", status: "answered", plan: [], activity: [], question: null, edits: [], answer: null, reason: "", usage: { steps: 2, inputTokens: 100, cachedTokens: 0, outputTokens: 10, money: "0.01", currency: "USD", seconds: 5 }, ...x }) as Turn;

beforeEach(() => {
  calls.length = 0; Object.keys(answers).forEach((k) => delete answers[k]);
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  set({ info: { version: "x", settings: { language: "ru", theme: "light" }, projects: [], model } as never, project: { path: "P", sources: [{ id: "s", level: 2, kind: "postgres" }], analyses: [], dashboards: [], trusted: true } as never, route: { name: "home" }, drafts: {} });
});
afterEach(cleanup);

describe("ответ в разговоре", () => {
  it("предположения одним списком: без номеров проверок, имена таблиц без кавычек, лишнее свёрнуто", async () => {
    const { Assumed } = await import("./Chat");
    const v = render(<Assumed items={["Дата — `day`", "Ч-06: Нет второй границы", "третье", "четвёртое", "пятое"]} />);
    expect(v.container.querySelectorAll(".note")).toHaveLength(1);
    expect(v.container.querySelector("code")!.textContent).toBe("day");
    expect(v.container.textContent).not.toContain("Ч-06");
    expect(within(v.container.querySelector("details")!).getAllByRole("listitem", { hidden: true })).toHaveLength(2);
    v.rerender(<Assumed items={["одно"]} />);
    expect(screen.getByText("Предположение:")).toBeTruthy();
  });
  it("черновик: вместо непроверенных чисел заглушки; пока идёт работа, шаги на виду", async () => {
    const { TurnView } = await import("./Chat");
    set({ drafts: { t1: "Всего {{}} за год" } });
    const live = turn({ status: "running", activity: [{ id: "a1", kind: "query", title: "Запрос", detail: "", status: "running", seconds: null, note: "Сначала {{}} итог" }] });
    const v = render(<TurnView turn={live} analysis="A" project="P" steers={[]} />);
    expect(screen.getAllByRole("img", { name: "число проверяется" })).toHaveLength(2);
    expect(v.container.textContent).not.toContain("{{");
    expect(screen.getByText("Черновик: числа ещё проверяются")).toBeTruthy();
    expect(v.container.querySelector(".work")).toBeNull();
    v.rerender(<TurnView turn={turn({ model: "m-1", activity: live.activity, answer: { text: "Готово", refs: {}, assumptions: [], notDone: [] } })} analysis="A" project="P" steers={[]} />);
    expect(v.container.querySelector("details.work")!.hasAttribute("open")).toBe(false);
    expect(v.container.querySelector(".tfoot")!.textContent).toContain("m-1");
  });
  it("исправить вопрос: отказ оставляет текст в поле, Escape возвращает как было", async () => {
    const { TurnView } = await import("./Chat");
    const onEdit = vi.fn(async () => false);
    render(<TurnView turn={turn({})} analysis="A" project="P" steers={[]} onEdit={onEdit} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить вопрос" }));
    const f = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(f, { target: { value: "Сколько за год?" } });
    fireEvent.keyDown(f, { key: "Enter" });
    await waitFor(() => expect(onEdit).toHaveBeenCalledWith("Сколько за год?"));
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("Сколько за год?");
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
    expect(screen.queryByRole("textbox")).toBeNull();
  });
  it("внешний инструмент: видно всё, что будет отправлено, дословно", async () => {
    const { TurnView } = await import("./Chat");
    const args = '{"query": "<b>отпуск</b>"}';
    render(<TurnView turn={turn({ status: "waiting", question: { id: "q", text: "Вызвать?", basis: args, affects: "external", options: [{ id: "0", label: "Разрешить один раз" }] } })} analysis="A" project="P" steers={[]} />);
    expect(document.querySelector("pre.extargs")!.textContent).toBe(args);
  });
});

describe("поле вопроса", () => {
  it("/ открывает команды, Enter подставляет текст, а не отправляет", async () => {
    const { Composer } = await import("./Composer");
    const send = vi.fn();
    render(<Composer id="x1" placeholder="?" onSend={send} />);
    const f = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(f, { target: { value: "/сра" } });
    const list = screen.getByRole("listbox", { name: "Команды" });
    expect(within(list).getAllByRole("option")).toHaveLength(1);
    fireEvent.keyDown(f, { key: "Enter" });
    expect(send).not.toHaveBeenCalled();
    expect(f.value).toContain("Сравни последний месяц");
    fireEvent.keyDown(f, { key: "Enter" });
    expect(send).toHaveBeenCalledTimes(1);
  });
  it("модель меняется у поля; без цены выбрать нельзя", async () => {
    const { Composer } = await import("./Composer");
    answers["model.use"] = { ...model, model: "small", active: { connection: "b", model: "small" } };
    render(<Composer id="x2" placeholder="?" onSend={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Модель: m-1" }));
    const no = screen.getByRole("menuitemradio", { name: /m-2/ });
    expect(no.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(no);
    expect(calls.some((c) => c[0] === "model.use")).toBe(false);
    fireEvent.click(screen.getByRole("menuitemradio", { name: /small/ }));
    await waitFor(() => expect(calls).toContainEqual(["model.use", { connection: "b", model: "small" }]));
    await waitFor(() => expect(getState().info!.model.model).toBe("small"));
  });
  it("добавленный файл заменяет выбор из другого источника и уходит вместе с вопросом", async () => {
    const { Composer } = await import("./Composer");
    const send = vi.fn();
    render(<Composer id="x3" placeholder="?" onSend={send} tables={[{ source: "s", name: "public.a" }]} />);
    set({ addPick: { to: "x3", refs: [{ source: "local", name: "plan" }] } });
    await waitFor(() => expect(getState().addPick).toBeNull());
    const f = screen.getByRole("textbox");
    fireEvent.change(f, { target: { value: "Итого?" } });
    fireEvent.keyDown(f, { key: "Enter" });
    expect(send).toHaveBeenCalledWith("Итого?", expect.anything(), [{ source: "local", name: "plan" }]);
  });
});

describe("подключения моделей", () => {
  it("модель из списка поставщика; без своей цены «Сохранить» закрыто; ключ уходит только в сохранение", async () => {
    const { ModelEditor } = await import("./Models");
    answers["model.list"] = { models: [{ id: "known", name: "", price }, { id: "odd", name: "", price: null }] };
    answers["model.save"] = model;
    const done = vi.fn();
    render(<ModelEditor kind="openai" onDone={done} onCancel={() => {}} />);
    const save = screen.getByRole("button", { name: "Сохранить" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(document.getElementById("m-key")!, { target: { value: "k-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Показать модели поставщика" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "odd" }));
    expect(save.disabled).toBe(true);
    expect(screen.getByText(/Чтобы сохранить, нужно: цены моделей/)).toBeTruthy();
    for (const [n, v] of [["Входные токены", "1,5"], ["Из кеша", "0,1"], ["Выходные токены", "4"]] as const) fireEvent.change(screen.getByLabelText(n), { target: { value: v } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(calls.find((c) => c[0] === "model.save")![1]).toEqual({ kind: "openai", key: "k-1", name: "", models: [{ id: "odd", price: { input: "1.5", cached: "0.1", output: "4" } }] });
  });
  it("платная проверка спрашивает, бесплатная локальная — нет", async () => {
    const { ModelsSection } = await import("./Models");
    answers["model.test"] = model;
    render(<ModelsSection m={model} />);
    fireEvent.click(within(screen.getByRole("article", { name: "Anthropic" })).getByRole("button", { name: "Проверить" }));
    expect(calls).toEqual([]);
    expect(screen.getByText("Платная проверка")).toBeTruthy();
    fireEvent.click(within(screen.getByRole("article", { name: "Мой сервер" })).getByRole("button", { name: "Проверить" }));
    await waitFor(() => expect(calls).toContainEqual(["model.test", { connection: "b", model: "small" }]));
  });
});

it("внешняя программа не запускается, пока человек не согласится", async () => {
  const { ExternalSection } = await import("./External");
  answers["mcp.list"] = { servers: [{ id: "x", name: "Вики", kind: "command", on: true, command: "npx", args: ["-y", "wiki"], url: "", envNames: [], hasKey: false, tools: [] }] };
  answers["mcp.check"] = answers["mcp.list"];
  render(<ExternalSection />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверить и показать инструменты" }));
  expect(calls.map((c) => c[0])).toEqual(["mcp.list"]);
  expect(document.querySelector("dialog pre")!.textContent).toBe("npx -y wiki");
  fireEvent.click(screen.getByRole("button", { name: "Запустить", hidden: true }));
  await waitFor(() => expect(calls).toContainEqual(["mcp.check", { id: "x" }]));
});

describe("таблица на дашборде", () => {
  it("длинный хвост дроби округлён, точное значение в подсказке", async () => {
    const { TilePreview } = await import("./Dashboard");
    const col = (name: string, type: string) => ({ name, type, unit: null, hidden: false });
    const tile = { id: "t1", title: "x", chart: { type: "table", y: [] }, state: "clean", stale: false, preview: [["А", "19791.200751445087", "50.7000000000000000"]],
      result: { ref: "r1", columns: [col("к", "text"), col("чек", "decimal"), col("доля", "decimal")], rows: 1, truncated: false, executedAt: "x", durationMs: 1 } };
    const { container } = render(<TilePreview tile={tile as never} max={5} />);
    const got = [...container.querySelectorAll("td button")];
    expect(got.map((b) => b.textContent!.replace(/\u00a0/g, " "))).toEqual(["19 791,20", "50,70"]);
    expect(got[0]!.getAttribute("title")!.replace(/\u00a0/g, " ")).toBe("19 791,200751445087");
  });
});

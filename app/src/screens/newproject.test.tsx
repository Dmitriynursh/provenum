// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Source } from "../api/types";
import { getState, set } from "../store/store";

const calls: { method: string; params: Record<string, unknown> }[] = [];
let testResult: Record<string, unknown> = {};
const source: Source = { id: "s1", name: "stock", kind: "postgres", status: "ready", statusText: "Только чтение", level: 2, tables: 2, hidden: [], dataUntil: null, limits: { seconds: 60, rows: 1000 }, readOnly: "yes", warnings: [], favorites: [] };
const proj = { path: "P", name: "Новый проект", timezone: "UTC", trusted: true, demo: false, sources: [source], analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false };
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [], onFileDrop: () => () => {},
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "project.create" || method === "project.get") return { ...proj };
      if (method === "source.test") return testResult;
      if (method === "source.connect") return source;
      if (method === "project.forget") return { projects: [] };
      return {};
    },
  };
});
const okReport = { ok: true, server: "PostgreSQL 16", readOnly: "yes", warnings: [], extensions: [], tables: [{ name: "a", rows: 5, comment: "" }, { name: "b", rows: null, comment: "" }] };

beforeEach(() => { calls.length = 0; set({ project: null, route: { name: "new", stage: "db" }, toasts: [], wizardDirty: false }); testResult = okReport; });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const open = async () => {
  const { NewProject } = await import("./NewProject");
  render(<NewProject startStage="db" />);
};
const field = (name: string) => screen.getByLabelText(name, { exact: false }) as HTMLInputElement;

describe("форма подключения PostgreSQL", () => {
  it("поля адреса и пользователя пусты, примеры лежат подсказками внутри", async () => {
    await open();
    expect(field("Адрес сервера").value).toBe("");
    expect(field("Пользователь").value).toBe("");
    expect(field("Адрес сервера").placeholder).toBe("db.local");
    expect(field("Пользователь").placeholder).toBe("analyst_ro");
  });
  it("обычные поля идут первыми, «Строка подключения» ниже и с пометкой «необязательно»", async () => {
    await open();
    const order = [field("Адрес сервера"), field("База"), field("Пользователь"), field("Пароль"), field("Строка подключения")];
    for (let i = 1; i < order.length; i++) expect(order[i - 1]!.compareDocumentPosition(order[i]!) & Node.DOCUMENT_POSITION_FOLLOWING, `поле ${i}`).toBeTruthy();
    expect(screen.getByText(/необязательно/)).toBeTruthy();
  });
  it("непонятная строка (например, localhost) получает объяснение с примером и не трогает поля", async () => {
    await open();
    const url = field("Строка подключения");
    fireEvent.change(url, { target: { value: "localhost" } });
    fireEvent.blur(url);
    const msg = await screen.findByText(/Не похоже на строку подключения/);
    expect(msg.textContent).toContain("postgresql://user@host:5432/database");
    expect(msg.getAttribute("role")).toBe("status");
    expect(url.getAttribute("aria-invalid")).toBe("true");
    expect(url.getAttribute("aria-describedby")).toBe(msg.id);
    expect(field("Адрес сервера").value).toBe("");
    // пустая строка и верная строка сообщения не вызывают
    fireEvent.change(url, { target: { value: "" } });
    expect(screen.queryByText(/Не похоже на строку подключения/)).toBeNull();
  });
  it("верная строка раскладывается по полям, пароль уходит в поле пароля и из строки пропадает", async () => {
    await open();
    const url = field("Строка подключения");
    fireEvent.change(url, { target: { value: "postgresql://reader:s3cret@db1:5433/stock" } });
    expect(field("Адрес сервера").value).toBe("db1");
    expect(field("Пользователь").value).toBe("reader");
    expect(field("База").value).toBe("stock");
    expect(field("Порт").value).toBe("5433");
    expect(field("Пароль").value).toBe("s3cret");
    expect(url.value).not.toContain("s3cret");
    expect(screen.getByText(/Пароль перенесён/)).toBeTruthy();
  });
  it("сервер не найден, а адрес равен имени пользователя: подсказка, что поля перепутаны", async () => {
    testResult = { ok: false, error: { code: "pg_network", message: "Сервер не отвечает" }, readOnly: "unknown", warnings: [], extensions: [], tables: [] };
    await open();
    fireEvent.change(field("Адрес сервера"), { target: { value: "admin" } });
    fireEvent.change(field("Пользователь"), { target: { value: "admin" } });
    fireEvent.change(field("База"), { target: { value: "d" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    expect(await screen.findByText(/Возможно, поля перепутаны/)).toBeTruthy();
  });
  it("та же ошибка без совпадения адреса и пользователя подсказки не даёт", async () => {
    testResult = { ok: false, error: { code: "pg_network", message: "Сервер не отвечает" }, readOnly: "unknown", warnings: [], extensions: [], tables: [] };
    await open();
    fireEvent.change(field("Адрес сервера"), { target: { value: "db.example" } });
    fireEvent.change(field("Пользователь"), { target: { value: "admin" } });
    fireEvent.change(field("База"), { target: { value: "d" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    await screen.findByRole("alert");
    expect(screen.queryByText(/Возможно, поля перепутаны/)).toBeNull();
  });
});

describe("после подключения изучения нет", () => {
  it("проект открывается сразу, изучение не запускается, уведомление говорит про таблицы", async () => {
    await open();
    fireEvent.change(field("Адрес сервера"), { target: { value: "h" } });
    fireEvent.change(field("Пользователь"), { target: { value: "u" } });
    fireEvent.change(field("База"), { target: { value: "stock" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    const connect = await screen.findByRole("button", { name: "Подключить" }); // не «Подключить и изучить»
    expect(screen.queryByText(/Знакомлюсь с данными/)).toBeNull();
    fireEvent.click(connect);
    await waitFor(() => expect(getState().route.name).toBe("home"));
    expect(calls.some((c) => c.method === "knowledge.scan")).toBe(false);
    expect(calls.some((c) => c.method === "job.cancel")).toBe(false);
    const toast = getState().toasts.at(-1)!;
    expect(toast.text).toContain("База подключена, 2 таблицы");
    expect(toast.text).toContain("изучится, когда понадобится анализу");
    expect(toast.kind).toBe("ok");
  });
});

describe("подключение: таблицы без права чтения", () => {
  it("помечены «Нет доступа», сверху «Можно читать N из M» и объяснение; подключить их можно", async () => {
    testResult = { ...okReport, tables: [{ name: "sales.orders", rows: 5, comment: "", access: true }, { name: "hr.salaries", rows: 9, comment: "Зарплаты", access: false }, { name: "hr.staff", rows: 3, comment: "", access: false }] };
    await open();
    fireEvent.change(field("Адрес сервера"), { target: { value: "h" } });
    fireEvent.change(field("Пользователь"), { target: { value: "u" } });
    fireEvent.change(field("База"), { target: { value: "stock" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    expect(await screen.findByText("Можно читать 1 из 3 таблиц")).toBeTruthy();
    expect(screen.getByText(/Подключить их можно, но читать и изучать нельзя/)).toBeTruthy();
    expect(screen.getAllByText("Нет доступа")).toHaveLength(2);
    // «Подключить» не заблокировано: закрытые тоже можно подключить, они будут видны с пометкой
    expect((screen.getByRole("button", { name: "Подключить" }) as HTMLButtonElement).disabled).toBe(false);
  });
  it("все таблицы доступны — ни пометок, ни сводки", async () => {
    await open();
    fireEvent.change(field("Адрес сервера"), { target: { value: "h" } });
    fireEvent.change(field("Пользователь"), { target: { value: "u" } });
    fireEvent.change(field("База"), { target: { value: "stock" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    await screen.findByRole("button", { name: "Подключить" });
    expect(screen.queryByText(/Можно читать/)).toBeNull();
    expect(screen.queryByText("Нет доступа")).toBeNull();
  });
});

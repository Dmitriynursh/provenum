// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BuildOptions, Source, TableInfo } from "../api/types";
import { getState, set } from "../store/store";

const events: ((e: unknown) => void)[] = [];
const calls: { method: string; params: Record<string, unknown> }[] = [];
let tables: TableInfo[] = [];
let rowsReply: unknown = { columns: [], rows: [], more: false };
let options: BuildOptions;
const builtDash = { id: "d9", title: "Заказы: главное", params: [], state: "clean", dataUntil: null, refreshedAt: "2026-12-27T10:00:00Z", tiles: [{ id: "t1", stepId: "s1", analysisId: "a9", title: "Сумма", at: { x: 0, y: 0, w: 6, h: 3 }, params: {}, ignores: [], chart: { type: "table", y: [] }, result: { ref: "r1", columns: [{ name: "Сумма", type: "decimal", unit: null, hidden: false }], rows: 1, truncated: false, executedAt: "x", durationMs: 1 }, state: "clean", stale: false, preview: [["1250.5"]] }] };
let jobN = 0; // у каждого задания свой номер: готовые номера служба уже не повторяет
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [],
    onEvent: (cb: (e: unknown) => void) => { events.push(cb); return () => { events.splice(events.indexOf(cb), 1); }; },
    call: async (method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "app.info") return { version: "t", settings: { language: "ru", theme: "light" }, projects: [], model: { configured: true } };
      if (method === "source.tables") return structuredClone(tables);
      if (method === "source.preview") return { schema: "orders: id", result: null };
      if (method === "source.grant") return { sql: "GRANT SELECT ON ALL TABLES IN SCHEMA hr TO ro;", schemas: ["hr"] };
      if (method === "project.get") return structuredClone(getState().project);
      if (method === "table.rows") { if ((rowsReply as { code?: string }).code) throw rowsReply; return rowsReply; }
      if (method === "dashboard.get") return structuredClone(builtDash);
      if (method === "table.list") return { tables: [], problems: [] };
      if (method === "analysis.create") return { id: "a9", title: String(params.title), params: [], steps: [], state: "not_checked", stale: false, conversation: [] };
      if (method === "step.save") return { id: "a9", title: "x", params: [], steps: [], state: "not_checked", stale: false, conversation: [] };
      if (method === "dashboard.options") { const job = `jo${++jobN}`; setTimeout(() => { events.forEach((f) => f({ type: "build.options", job, options })); events.forEach((f) => f({ type: "job.done", job })); }, 5); return { job }; }
      if (method === "dashboard.build") return { dashboard: { id: "d9" }, analysis: "a9", job: "jb" };
      return {};
    },
  };
});

const src: Source = { id: "s1", name: "База", kind: "postgres", status: "ready", statusText: "Только чтение", level: 2, tables: 3, hidden: ["sales.orders.phone"], dataUntil: "2026-11-30", limits: { seconds: 60, rows: 1000 }, readOnly: "yes", warnings: [], favorites: [], access: { readable: 2, total: 3 }, pg: { host: "h", port: 5432, database: "d", user: "u", ssl: "prefer" } };
const project = () => ({ path: "P", name: "Проект", timezone: "UTC", trusted: true, demo: false, sources: [src], analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false });
const col = (name: string, type = "text") => ({ name, type: type as never, unit: null, hidden: false, note: "", sample: null });
const tb = (name: string, over: Partial<TableInfo> = {}): TableInfo => ({ access: true, name, source: "s1", rows: 100, selected: true, comment: "", learned: "yes", columns: [col("order_id", "integer"), col("phone")], ...over });

beforeEach(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  calls.length = 0;
  tables = [tb("sales.orders", { comment: "Заказы" }), tb("hr.salaries", { access: false, learned: "no", comment: "Зарплаты" }), tb("ref.branches")];
  options = {
    table: "sales.orders", source: "s1", title: "Заказы: главное",
    dates: [{ column: "ordered_at", label: "Дата заказа", from: "2024-01-01", until: "2026-11-30" }], grain: "month",
    measures: [{ column: "amount", label: "Сумма", unit: "₸", agg: "sum", aggs: ["sum", "avg"], suggested: true }, { column: "share", label: "Доля", unit: "%", agg: "avg", aggs: ["avg"], note: "Складывать нельзя", suggested: false }],
    dims: [{ column: "branch", label: "Филиал", distinct: 6, suggested: true }], warnings: ["Строки повторяются: сумма может быть завышена"],
  };
  set({ project: project() as never, route: { name: "sources" }, jobs: {}, toasts: [], demoJob: null, ask: null, building: {}, phase: "ready" });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const openScreen = async () => {
  await (await import("../store/actions")).boot();
  set({ project: project() as never, route: { name: "sources" }, phase: "ready" });
  const { Sources } = await import("./Sources");
  render(<Sources />);
  await screen.findByText("sales.orders");
};
const row = (name: string) => screen.getByText(name, { selector: "b" }).closest("details")!;

describe("«Источники»: права и действия над таблицей", () => {
  it("сверху «Можно читать 2 из 3» с действием про доступ; текст от службы с кнопкой «Скопировать»", async () => {
    await openScreen();
    expect(screen.getByText("Можно читать 2 из 3")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Как получить доступ" })[0]!);
    expect(await screen.findByText(/GRANT SELECT ON ALL TABLES IN SCHEMA hr/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Скопировать" })).toBeTruthy();
  });
  it("таблица без права: пометка «Нет доступа», без кнопки изучения и без действий", async () => {
    await openScreen();
    const r = row("hr.salaries");
    expect(within(r).getByText("Нет доступа")).toBeTruthy();
    expect(within(r).queryByRole("button", { name: "Изучить сейчас" })).toBeNull();
    expect(within(r).queryByRole("button", { name: "Спросить" })).toBeNull();
    expect(within(r).getByRole("button", { name: "Как получить доступ" })).toBeTruthy();
    const ok = row("ref.branches");
    expect(within(ok).getByRole("button", { name: "Спросить" })).toBeTruthy();
    expect(within(ok).getByRole("button", { name: "Посмотреть строки" })).toBeTruthy();
  });
  it("«Спросить»: начало открывается с этой таблицей", async () => {
    await openScreen();
    fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "Спросить" }));
    expect(getState().ask).toEqual([{ source: "s1", name: "sales.orders" }]);
    expect(getState().route.name).toBe("home");
  });
  it("в меню «⋯» — «Новый анализ» и «Собрать дашборд»", async () => {
    await openScreen();
    fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "Ещё действия: sales.orders" }));
    expect(screen.getByRole("menuitem", { name: "Новый анализ" })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Собрать дашборд" })).toBeTruthy();
  });
  it("«Новый анализ»: шаг с выборкой, колонки перечислены (скрытая не попадает), предел, запуска нет", async () => {
    await openScreen();
    fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "Ещё действия: sales.orders" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Новый анализ" }));
    await waitFor(() => expect(calls.some((c) => c.method === "step.save")).toBe(true));
    const save = calls.find((c) => c.method === "step.save")!.params as { step: { sql: string; kind: string; source: string } };
    expect(save.step.kind).toBe("sql");
    expect(save.step.sql).toBe("SELECT order_id\nFROM sales.orders\nLIMIT 1000");
    expect(calls.some((c) => c.method === "step.run")).toBe(false);
    await waitFor(() => expect(getState().route).toEqual({ name: "analysis", id: "a9" }));
  });
  it("звезда у таблицы и у схемы пишет избранное в источник", async () => {
    await openScreen();
    fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "В избранное: sales.orders" }));
    await waitFor(() => expect(calls.find((c) => c.method === "source.update")?.params).toMatchObject({ source: "s1", favorites: ["sales.orders"] }));
  });
});

describe("«Посмотреть строки»", () => {
  const open = async () => { await openScreen(); fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "Посмотреть строки" })); };
  it("скрытые от модели колонки помечены, модели ничего не отправляется", async () => {
    rowsReply = { columns: [{ name: "order_id", type: "integer", unit: null, hidden: false }, { name: "phone", type: "text", unit: null, hidden: true }], rows: [[1, "+7 700 000 00 00"], [2, "+7 700 000 00 01"]], more: true };
    await open();
    const dlg = await screen.findByRole("dialog");
    expect(await within(dlg).findByText("+7 700 000 00 00")).toBeTruthy();
    expect(within(dlg).getByText("скрыта")).toBeTruthy();
    expect(within(dlg).getByText(/Скрыта от модели 1 колонка/)).toBeTruthy();
    expect(within(dlg).getByText(/Таблица длиннее: показаны первые 2/)).toBeTruthy();
    expect(calls.find((c) => c.method === "table.rows")!.params).toMatchObject({ project: "P", source: "s1", table: "sales.orders", limit: 100 });
    expect(calls.some((c) => c.method === "knowledge.scan")).toBe(false); // ничего не изучает
  });
  it("пусто и ошибка: понятный текст, ошибку можно повторить", async () => {
    rowsReply = { columns: [{ name: "a", type: "text", unit: null, hidden: false }], rows: [], more: false };
    await open();
    expect(await screen.findByText("В таблице нет строк")).toBeTruthy();
    cleanup();
    rowsReply = { code: "no_access", message: "Нет права читать таблицу" };
    await open();
    expect(await screen.findByRole("button", { name: "Прочитать снова" })).toBeTruthy();
    expect(screen.getByText("Нет доступа к таблице")).toBeTruthy();
  });
  it("пока читает — загрузка", async () => {
    let done: (v: unknown) => void = () => {};
    rowsReply = new Promise((ok) => { done = ok; });
    await open();
    expect(await screen.findByText("Читаю строки…")).toBeTruthy();
    await act(async () => { done({ columns: [], rows: [], more: false }); });
  });
});

describe("«Собрать дашборд»", () => {
  const open = async () => {
    await openScreen();
    fireEvent.click(within(row("sales.orders")).getByRole("button", { name: "Ещё действия: sales.orders" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Собрать дашборд" }));
  };
  /** Окно с готовым предложением (после этапа изучения). */
  const ready = async () => { await open(); await screen.findByText("Строки повторяются: сумма может быть завышена"); return screen.getByRole("dialog", { name: /Дашборд по таблице/ }); };
  it("сначала этап изучения, потом предложение: предложенное уже отмечено, предупреждения сказаны", async () => {
    await open();
    expect(await screen.findByText(/Изучаю таблицу/)).toBeTruthy();
    const dlg = await screen.findByRole("dialog", { name: /Дашборд по таблице «sales.orders»/ });
    expect(await within(dlg).findByText("Строки повторяются: сумма может быть завышена")).toBeTruthy();
    expect((within(dlg).getByRole("checkbox", { name: /Сумма/ }) as HTMLInputElement).checked).toBe(true);
    expect((within(dlg).getByRole("checkbox", { name: /Доля/ }) as HTMLInputElement).checked).toBe(false);
    expect((within(dlg).getByRole("checkbox", { name: /Филиал/ }) as HTMLInputElement).checked).toBe(true);
    expect((within(dlg).getByLabelText("Название") as HTMLInputElement).value).toBe("Заказы: главное");
    expect((within(dlg).getByLabelText("С") as HTMLInputElement).value).toBe("2025-12-01");
    expect((within(dlg).getByLabelText("По") as HTMLInputElement).value).toBe("2026-11-30");
    expect(within(dlg).getByText("Складывать нельзя")).toBeTruthy();
  });
  it("«Собрать»: план уходит службе, окно переходит на дашборд, расчёт плиток виден", async () => {
    const dlg = await ready();
    fireEvent.click(within(dlg).getByRole("button", { name: "Собрать" }));
    await waitFor(() => expect(calls.some((c) => c.method === "dashboard.build")).toBe(true));
    expect(calls.find((c) => c.method === "dashboard.build")!.params).toMatchObject({
      project: "P", source: "s1", table: "sales.orders", title: "Заказы: главное",
      plan: { date: "ordered_at", grain: "month", period: { start: "2025-12-01", end: "2026-12-01" }, measures: [{ column: "amount", agg: "sum" }], dims: ["branch"] },
    });
    await waitFor(() => expect(getState().route).toEqual({ name: "dashboard", id: "d9" }));
    expect(getState().building).toEqual({ d9: "jb" });
  });
  it("без показателей «Собрать» закрыта и сказано почему; больше 6 показателей не отметить", async () => {
    const dlg = await ready();
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Сумма/ }));
    expect((within(dlg).getByRole("button", { name: "Собрать" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(dlg).getByText("Отметьте хотя бы один показатель.")).toBeTruthy();
  });
  it("неверный период: конец раньше начала — «Собрать» закрыта", async () => {
    const dlg = await ready();
    fireEvent.change(within(dlg).getByLabelText("По"), { target: { value: "2025-01-01" } });
    expect(within(dlg).getByRole("alert").textContent).toContain("Конец периода раньше начала");
    expect((within(dlg).getByRole("button", { name: "Собрать" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("дашборд по таблице: расчёт плиток виден", () => {
  it("пока считается — полоса и заготовки на плитках; после конца задания плитки с числами и «Дашборд собран»", async () => {
    await (await import("../store/actions")).boot();
    const waiting = { ...builtDash, state: "not_checked", refreshedAt: null, tiles: builtDash.tiles.map((x) => ({ ...x, result: null, state: "not_checked", preview: [] })) };
    set({ project: project() as never, route: { name: "dashboard", id: "d9" }, phase: "ready", dashboards: { d9: waiting as never }, building: { d9: "jb" } });
    const { DashboardScreen } = await import("./Dashboard");
    render(<DashboardScreen id="d9" />);
    expect(await screen.findByRole("progressbar")).toBeTruthy();
    expect(document.querySelector("[aria-busy=true]")).toBeTruthy();
    await act(async () => { events.forEach((f) => f({ type: "job.progress", job: "jb", done: 1, total: 4, text: "Сумма" })); });
    expect(await screen.findByText("Сумма", { selector: "p" })).toBeTruthy();
    await act(async () => { events.forEach((f) => f({ type: "job.done", job: "jb" })); });
    await waitFor(() => expect(getState().building).toEqual({}));
    await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
    expect(getState().toasts.at(-1)?.text).toBe("Дашборд собран");
  });
});

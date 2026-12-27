import { drafts } from "../lib/draft";
// @vitest-environment jsdom
// Экран дашборда 0.4.0 на поддельной службе: отбор щелчком, фильтры, панель настройки, показ, строки, быстрые периоды, текстовые плитки.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { CoreEvent } from "../api/types";
import { FakeCore } from "../api/fake";
import { seedEditor } from "../api/fake/editor";
import { set } from "../store/store";

vi.mock("echarts/core", async (orig) => {
  const m = await orig<typeof import("echarts/core")>();
  const stub = { setOption() {}, on() {}, off() {}, resize() {}, dispose() {}, getZr: () => ({ on() {}, off() {} }) };
  return { ...m, init: () => stub };
});

let core: FakeCore;
let path: string;
let emit: (e: CoreEvent) => void = () => {}; // события службы доходят до окна только там, где тест сам запустил boot()
const subs = new Set<(e: CoreEvent) => void>(); // все подписчики окна; служба шлёт им события, только когда тест включил live
let live = false;
const calls: { method: string; params: Record<string, unknown> }[] = [];
const delays: Record<string, number> = {}; // искусственная задержка ответов службы: проверка «старое число под новым периодом»
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: (cb: (e: CoreEvent) => void) => { emit = cb; subs.add(cb); return () => { subs.delete(cb); }; }, restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [], pickSave: async () => null,
    call: async (method: string, params: Record<string, unknown>) => { calls.push({ method, params }); if (delays[method]) await new Promise((r) => setTimeout(r, delays[method])); return structuredClone(await core.handle(method as never, params as never)); },
  };
});

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never;
  globalThis.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as never;
});

beforeEach(async () => {
  live = false;
  core = new FakeCore((e) => { if (live) subs.forEach((f) => f(e)); });
  core.settings.language = "ru"; // служба отвечает фразами на языке человека
  path = [...core.projects.keys()][0]!;
  const ps = core.projects.get(path)!;
  seedEditor(ps);
  const d = ps.dashboards.find((x) => x.id === "ded")!;
  d.params = [{ name: "period", type: "date_range", value: { start: "2026-11-01", end: "2026-12-01" } }];
  calls.length = 0;
  for (const k of Object.keys(delays)) delete delays[k];
  const project = await core.handle("project.open" as never, { path } as never);
  set({ project: structuredClone(project) as never, dashboards: {}, toasts: [], info: { version: "0.4.0", settings: { language: "ru", theme: "light" }, projects: [], model: { configured: false } } as never });
});
afterEach(() => { cleanup(); drafts.clear(`dash:${path}:ded`); // черновик одного теста не достаётся следующему
  document.body.removeAttribute("data-present"); });

const open = async () => {
  const { DashboardScreen } = await import("./Dashboard");
  render(<DashboardScreen id="ded" />);
  await screen.findByText("Выручка по филиалам");
  await screen.findByRole("listitem", { name: /^Астана:/ }, { timeout: 4000 });
};
const tileOf = (name: string) => document.querySelector(`section.tile[aria-label="${name}"]`) as HTMLElement;
const kpi = (name: string) => within(tileOf(name)).getByRole("button", { name: /\d/ });
const setup = async (name: string, tab?: string) => {
  fireEvent.click(screen.getByRole("button", { name: `Настроить плитку «${name}»` }));
  const panel = await screen.findByRole("form", { name });
  if (tab) fireEvent.click(within(panel).getByRole("tab", { name: tab }));
  return panel;
};

describe("дашборд 0.4.0", () => {
  it("щелчок по столбцу отбирает остальные плитки, повтор и «Сбросить» возвращают; в файл ничего не пишется", async () => {
    await open();
    const before = kpi("Выручка").textContent;
    const savesBefore = calls.filter((c) => c.method === "dashboard.save").length;
    fireEvent.click(screen.getByRole("listitem", { name: /^Астана:.*отберёт остальные/ }));
    await screen.findByText(/Отбор щелчком/);
    await waitFor(() => expect(kpi("Выручка").textContent).not.toBe(before));
    expect(calls.filter((c) => c.method === "dashboard.save").length).toBe(savesBefore);
    fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
    await waitFor(() => expect(screen.queryByText(/Отбор щелчком/)).toBeNull());
    await waitFor(() => expect(kpi("Выручка").textContent).toBe(before));
  });
  it("0.4.1: после «Обновить» отбор считается заново, а возврат к прежнему отбору не остаётся со старыми числами", async () => {
    // служба хранит временный результат только для последнего вида и забывает его после обычного обновления
    let fresh = "";
    const handle = core.handle.bind(core) as (m: string, p: Record<string, unknown>) => Promise<unknown>;
    core.handle = (async (m: string, p: Record<string, unknown>) => {
      if (m === "dashboard.refresh") {
        const job = `quick-${calls.length}`;
        setTimeout(() => { fresh = p.live ? JSON.stringify(p.live) : ""; emit({ type: "dashboard.changed", project: path, dashboard: "ded" } as CoreEvent); emit({ type: "job.done", job } as CoreEvent); }, 20);
        return { job };
      }
      const r = structuredClone(await handle(m, p)) as { tiles: { stale: boolean; kind?: string }[] };
      if (m === "dashboard.get" && p.live && JSON.stringify(p.live) !== fresh) r.tiles.forEach((x) => { x.stale = true; });
      return r;
    }) as never;
    const live = () => calls.filter((c) => c.method === "dashboard.refresh" && c.params.live).length;
    const kept = (await import("../store/store")).getState();
    await (await import("../store/actions")).boot();
    set({ project: kept.project, dashboards: {}, info: kept.info });
    calls.length = 0;
    await open();
    const bar = (n: string) => screen.getByRole("listitem", { name: new RegExp(`^${n}:.*отберёт остальные`) });
    fireEvent.click(bar("Астана"));
    await waitFor(() => expect(live()).toBe(1));
    fireEvent.click(bar("Алматы"));
    await waitFor(() => expect(live()).toBe(2));
    fireEvent.click(bar("Астана"));
    await waitFor(() => expect(live()).toBe(3));
    await new Promise((r) => setTimeout(r, 400)); // ответ службы «дашборд изменился» новым поводом не считается
    expect(live()).toBe(3);
    fireEvent.click(screen.getByRole("button", { name: /^Обновить/ }));
    await waitFor(() => expect(live()).toBe(4), { timeout: 4000 });
    const order = calls.filter((c) => c.method === "dashboard.refresh").map((c) => !!c.params.live);
    expect(order.slice(-2)).toEqual([false, true]);
    emit = () => {};
  });
  it("паспорт остаётся доступным: меню у столбца и «Значения плитки» с клавиатуры", async () => {
    await open();
    const b = screen.getByRole("listitem", { name: /^Астана:.*отберёт остальные/ });
    fireEvent.contextMenu(b);
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Откуда это число" })).toBeTruthy();
    expect(within(menu).getByRole("menuitem", { name: "Показать строки" })).toBeTruthy();
    fireEvent.keyDown(menu, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  });
  it("«Показать строки»: сумма строк совпала с числом", async () => {
    await open();
    fireEvent.contextMenu(screen.getByRole("listitem", { name: /^Алматы:.*отберёт остальные/ }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Показать строки" }));
    expect(await screen.findByText(/совпала с числом/)).toBeTruthy();
    expect(calls.some((c) => c.method === "result.rows")).toBe(true);
  });
  it("фильтр по колонке: числа меняются, плитка без этой таблицы помечена с причиной", async () => {
    await open();
    const before = kpi("Выручка").textContent;
    fireEvent.click(screen.getByRole("button", { name: "Фильтр" }));
    fireEvent.click(await screen.findByRole("button", { name: /Филиал/ }));
    const box = await screen.findByRole("dialog", { name: /Значения: Филиал/ });
    fireEvent.click(await within(box).findByRole("checkbox", { name: /Астана/ }));
    await waitFor(() => expect(kpi("Выручка").textContent).not.toBe(before));
    await waitFor(() => expect(document.body.textContent).toMatch(/фильтр не действует: Запрос плитки читает таблицу crm\.leads/), { timeout: 4000 });
    const save = calls.filter((c) => c.method === "dashboard.save").at(-1)!;
    expect((save.params.filters as { values: string[] }[])[0]!.values).toEqual(["Астана"]);
    // фильтр можно убрать, число возвращается
    fireEvent.click(screen.getByRole("button", { name: /Убрать фильтр «Филиал»/ }));
    await waitFor(() => expect(kpi("Выручка").textContent).toBe(before));
  });
  it("быстрый период: выбор запоминается как «этот месяц», даты видны", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: /Параметры:/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Прошлый месяц" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "dashboard.save").length).toBeGreaterThan(0));
    const save = calls.filter((c) => c.method === "dashboard.save").at(-1)!;
    expect((save.params.params as { value: { preset: string; start: string } }[])[0]!.value).toMatchObject({ preset: "prev_month", start: "2026-11-01" });
    expect(screen.getByRole("button", { name: /Параметры:.*Прошлый месяц.*01\.11\.2026/ })).toBeTruthy();
  });
  it("показ: без панелей, Esc возвращает, фокус на кнопке «Показ»", async () => {
    await open();
    const btn = screen.getByRole("button", { name: "Показ" });
    btn.focus();
    fireEvent.click(btn);
    expect(document.body.hasAttribute("data-present")).toBe(true);
    expect(screen.getByRole("button", { name: /Выйти из показа/ })).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(document.body.hasAttribute("data-present")).toBe(false));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Показ" })));
  });
  it("плитка на весь экран: Esc возвращает, фокус возвращается на кнопку", async () => {
    await open();
    const b = screen.getByRole("button", { name: "На весь экран: Выручка по филиалам" });
    b.focus();
    fireEvent.click(b);
    expect(await screen.findByRole("dialog", { name: "Выручка по филиалам" })).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Выручка по филиалам" })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "На весь экран: Выручка по филиалам" })));
  });
  it("правка: плитка выбрана, справа панель; изменение сохраняется само, «Как в анализе» возвращает общий вид", async () => {
    await open();
    const panel = await setup("Выручка по филиалам", "Оформление");
    const labels = within(panel).getByLabelText("Подписи значений");
    fireEvent.change(labels, { target: { value: "last" } });
    await waitFor(() => {
      const save = calls.filter((c) => c.method === "dashboard.save").at(-1);
      expect((save?.params.tiles as { id: string; view: { look: { labels: string } } | null }[]).find((t) => t.id === "b1")!.view?.look.labels).toBe("last");
    });
    // отмена возвращает прежнее
    fireEvent.click(within(panel).getByRole("button", { name: "Отменить" }));
    await waitFor(() => expect((within(panel).getByLabelText("Подписи значений") as HTMLSelectElement).value).toBe("all"));
    // «Как в анализе»: свой вид снимается
    fireEvent.click(within(panel).getByRole("button", { name: "Как в анализе" }));
    await waitFor(() => {
      const save = calls.filter((c) => c.method === "dashboard.save").at(-1);
      expect((save?.params.tiles as { id: string; view: unknown }[]).find((t) => t.id === "b1")!.view).toBeNull();
    });
  });
  it("недоступное объясняется: «Прочее» без предела, проценты при известной единице, ноль у столбцов", async () => {
    await open();
    const panel = await setup("Товары");
    expect(within(panel).getByText(/Сначала задайте «Показать не больше»/)).toBeTruthy();
    fireEvent.click(within(panel).getByRole("tab", { name: "Оформление" }));
    expect(within(panel).getByText(/известная единица, это не доля/)).toBeTruthy();
    expect((within(panel).getByRole("checkbox", { name: "Показывать долю в процентах" }) as HTMLInputElement).disabled).toBe(true);
    expect(within(panel).getByText(/ноль на оси обязателен/)).toBeTruthy();
    const min = within(panel).getByLabelText("Ось Y от");
    fireEvent.change(min, { target: { value: "50" } });
    expect(await within(panel).findByText(/граница не принята/)).toBeTruthy();
  });
  it("плитки «Заголовок» и «Текст»: добавляются, у текста нет состояния и написано, что он человеческий", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Заголовок раздела/ }));
    await waitFor(() => {
      const save = calls.filter((c) => c.method === "dashboard.save").at(-1);
      expect((save?.params.tiles as { kind?: string; text?: string }[]).some((t) => t.kind === "title" && !!t.text)).toBe(true);
    });
    expect(await screen.findByText("Это текст человека: проверок и отметки состояния у него нет.")).toBeTruthy();
  });
  it("текст плитки рисуется безопасной разметкой: жирный есть, ссылки и картинки нет", async () => {
    await open();
    const note = screen.getByRole("note", { name: "Текст" });
    expect(within(note).getByText("30 ноября").tagName).toBe("B");
    expect(note.querySelector("img, a[href^=http]")).toBeNull();
  });
  it("провал по дате: вниз по датам, дорожка, «Назад», выход на «Весь период»", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Выручка по месяцам" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Значения плитки…" }));
    const dlg = await screen.findByRole("dialog", { name: /Значения: Выручка по месяцам/ });
    fireEvent.click(await within(dlg).findByRole("button", { name: "Действия" }));
    fireEvent.click(within(dlg).getByRole("menuitem", { name: "Провалиться: по дням" }));
    const nav = await screen.findByRole("navigation", { name: "Провал по датам" });
    expect(within(nav).getByText("Весь период")).toBeTruthy();
    await waitFor(() => expect(calls.some((c) => c.method === "dashboard.get" && (c.params.live as { drill?: Record<string, { grain: string }> })?.drill?.m1?.grain === "day")).toBe(true));
    // «Назад» поднимает на шаг, «Весь период» убирает дорожку
    fireEvent.click(within(nav).getByRole("button", { name: "Назад" }));
    await waitFor(() => expect(screen.queryByRole("navigation", { name: "Провал по датам" })).toBeNull());
  });
  it("план ссылкой на шаг: подходящие выбираются, неподходящие названы с причиной", async () => {
    await open();
    const panel = await setup("Выручка", "Оформление");
    fireEvent.change(within(panel).getByLabelText("Сравнить с"), { target: { value: "plan" } });
    fireEvent.change(await within(panel).findByLabelText("Откуда план", { selector: "select" }), { target: { value: "step" } });
    const pick = await within(panel).findByLabelText("Шаг");
    const opts = [...pick.querySelectorAll("option")] as HTMLOptionElement[];
    const orders = opts.find((o) => o.textContent!.startsWith("Продаж ("))!;
    expect(orders.disabled).toBe(true);
    expect(orders.textContent).toContain("другая единица");
    const branch = opts.find((o) => o.textContent!.startsWith("Выручка по филиалам"))!;
    expect(branch.disabled).toBe(true);
    expect(branch.textContent).toContain("не одна строка и одна колонка");
    const check = opts.find((o) => o.textContent!.startsWith("Средний чек"))!;
    expect(check.disabled).toBe(false);
    fireEvent.change(pick, { target: { value: check.value } });
    await waitFor(() => {
      const save = calls.filter((c) => c.method === "dashboard.save").at(-1);
      expect((save?.params.tiles as { id: string; compare: unknown }[]).find((t) => t.id === "k1")!.compare).toEqual({ with: "plan", plan: { analysisId: "ed", stepId: "ed-check", column: "чек" } });
    });
    await waitFor(() => expect(document.body.textContent).toMatch(/к плану/));
  });
  it("старое число ни в один момент не стоит с зелёной отметкой под новым периодом; потом плитки считаются сами", async () => {
    delays["dashboard.save"] = 400; delays["dashboard.refresh"] = 500;
    await open();
    const old = kpi("Выручка").textContent;
    fireEvent.click(screen.getByRole("button", { name: /Параметры:/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Прошлый квартал" }));
    fireEvent.keyDown(window, { key: "Escape" });
    const t0 = Date.now(); let newNumber = false, sawStale = false;
    while (Date.now() - t0 < 6000 && !newNumber) {
      const now = kpi("Выручка");
      const header = screen.queryByRole("button", { name: /Параметры:.*Прошлый квартал/ });
      const dots = [...document.querySelectorAll(".tile.kpi [role=img]")].map((e) => e.getAttribute("aria-label"));
      if (now.textContent === old && header) {
        expect(dots, "старое число под новым периодом").not.toContain("Проверено");
        expect(document.body.textContent, "общая отметка").not.toMatch(/ПроверкаПроверено|Проверено\d/);
        sawStale = sawStale || dots.includes("Устарело");
        }
      if (now.textContent !== old) newNumber = true;
      await new Promise((r) => setTimeout(r, 30));
    }
    expect(sawStale).toBe(true);
    expect(newNumber).toBe(true); // пересчёт запустился сам, без кнопки «Обновить»
    await waitFor(() => expect(calls.some((c) => c.method === "dashboard.refresh")).toBe(true), { timeout: 3000 });
    await waitFor(() => expect([...document.querySelectorAll(".tile.kpi [role=img]")].map((e) => e.getAttribute("aria-label"))).toContain("Проверено"), { timeout: 4000 });
  });
  it("неверный период не считается: ждём исправления", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: /Параметры:/ }));
    const to = await screen.findByLabelText("Последний день периода");
    fireEvent.change(to, { target: { value: "2026-10-01" } }); // конец раньше начала
    await new Promise((r) => setTimeout(r, 1300));
    expect(calls.filter((c) => c.method === "dashboard.refresh")).toHaveLength(0);
  });
  it("узкое окно: пока открыта настройка плитки, левая панель сворачивается и потом возвращается; сам открыл — не трогаем", async () => {
    const { getPanels, resetPanels } = await import("../lib/panels");
    resetPanels();
    const w0 = innerWidth;
    Object.defineProperty(window, "innerWidth", { value: 1000, configurable: true });
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Настроить плитку «Выручка по филиалам»" }));
    await waitFor(() => expect(getPanels().hL).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Закрыть настройку" }));
    await waitFor(() => expect(getPanels().hL).toBe(false));
    // человек открыл панель сам, пока настройка открыта: снова не прячем
    fireEvent.click(screen.getByRole("button", { name: "Настроить плитку «Выручка по филиалам»" }));
    await waitFor(() => expect(getPanels().hL).toBe(true));
    const { show } = await import("../lib/panels");
    show("L");
    await new Promise((r) => setTimeout(r, 100));
    expect(getPanels().hL).toBe(false);
    Object.defineProperty(window, "innerWidth", { value: w0, configurable: true });
  });
  it("0.5.0: недоступный вид остаётся видимым с причиной и щелчком не выбирается", async () => {
    await open();
    const panel = await setup("Выручка по филиалам");
    const kind = within(panel).getByRole("radio", { name: "Сводная таблица" });
    expect(kind.getAttribute("aria-disabled")).toBe("true");
    expect(kind.getAttribute("title")).toBeTruthy();
    const n = calls.filter((c) => c.method === "dashboard.save").length;
    fireEvent.click(kind);
    expect(within(panel).getByText(/^Сводная таблица: /)).toBeTruthy();
    expect(calls.filter((c) => c.method === "dashboard.save").length).toBe(n);
    fireEvent.click(within(panel).getByRole("radio", { name: "Круг" }));
    await waitFor(() => expect((calls.filter((c) => c.method === "dashboard.save").at(-1)?.params.tiles as { id: string; view: { type: string } }[]).find((x) => x.id === "b1")!.view.type).toBe("pie"));
  });
  it("0.5.0: страница добавляется, плитки остаются на первой, удаление возвращается кнопкой «Отменить»", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Добавить страницу/ }));
    expect(await screen.findByText("Что показать на странице?")).toBeTruthy();
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(["Страница 1", "Страница 2"]);
    fireEvent.click(screen.getByRole("tab", { name: "Страница 1" }));
    await waitFor(() => expect(tileOf("Выручка по филиалам")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: /Действия со страницей «Страница 1»/ }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Удалить страницу" }));
    await waitFor(() => expect(tileOf("Выручка по филиалам")).toBeNull());
    const { getState } = await import("../store/store");
    getState().toasts.at(-1)!.action!.run();
    await waitFor(() => expect(tileOf("Выручка по филиалам")).toBeTruthy());
    const save = calls.filter((c) => c.method === "dashboard.save").at(-1)!;
    expect((save.params.pages as unknown[]).length).toBe(2);
  });
  it("0.5.0: выбор кнопками уходит службе, смена вида объясняется словами", async () => {
    const kept = (await import("../store/store")).getState();
    await (await import("../store/actions")).boot();
    set({ project: kept.project, dashboards: {}, info: kept.info });
    live = true;
    await open();
    const made = await core.handle("dashboard.tile" as never, { project: path, dashboard: "ded", pick: { source: core.projects.get(path)!.sources[0]!.id, table: "finance.receivables_by_age", date: null, grain: null, measures: [{ column: null, agg: "count" }], dims: [] } } as never) as { tile: string; type: string; dashboard: { tiles: { id: string; title: string }[] } };
    expect(made.type).toBe("number");
    set({ dashboards: { ded: made.dashboard } } as never);
    const title = made.dashboard.tiles.find((x) => x.id === made.tile)!.title;
    await waitFor(() => expect(tileOf(title)).toBeTruthy());
    const panel = await setup(title);
    fireEvent.change(await within(panel).findByLabelText("По времени", {}, { timeout: 4000 }), { target: { value: "month" } });
    await waitFor(() => expect((calls.filter((c) => c.method === "dashboard.tile").at(-1)?.params.pick as { grain: string })?.grain).toBe("month"), { timeout: 4000 });
    expect(await screen.findByText(/Вид сменился: Число → Линия/, {}, { timeout: 4000 })).toBeTruthy();
  });
  it("0.5.0: «Отменить» возвращает удалённую плитку и не откатывает сделанное после удаления", async () => {
    await open();
    fireEvent.click(within(tileOf("Товары")).getAllByRole("button", { name: "Товары" }).at(-1)!);
    fireEvent.click(await screen.findByRole("menuitem", { name: /Убрать|Удалить/ }));
    await waitFor(() => expect(tileOf("Товары")).toBeNull());
    const { getState } = await import("../store/store");
    const undo = getState().toasts.at(-1)!.action!;
    const panel = await setup("Выручка по филиалам");
    const name = within(panel).getByLabelText("Название плитки");
    fireEvent.change(name, { target: { value: "Филиалы" } });
    fireEvent.blur(name);
    await waitFor(() => expect(tileOf("Филиалы")).toBeTruthy());
    undo.run();
    await waitFor(() => expect(tileOf("Товары")).toBeTruthy());
    expect(tileOf("Филиалы")).toBeTruthy();
  });
});


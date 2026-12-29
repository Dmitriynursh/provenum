// Действия окна: загрузка, события ядра, переходы. Экраны вызывают их, а не меняют состояние сами.
import { CoreError, call, notify, initClient, onEvent, restartCore, toRpcError } from "../api/client";
import type { Analysis, CoreEvent, Dashboard, ModelStatus, Param, Project, RpcError, Settings } from "../api/types";
import { setLang, t } from "../i18n";
import { analysisKey, isBlocking, saves } from "../lib/queue";
import { dirtyLabels, flushAll, hasPendingFlush } from "../lib/dirty";
import { LIM, MIN_MID, getPanels, hide as hidePanel, show as showPanel } from "../lib/panels";
import { drafts } from "../lib/draft";
import { flushClientReports, reportClient } from "../lib/diag";
import { periodProblem } from "./edits";
import { applyStyle } from "../lib/style";
import { setZoom } from "../lib/zoom";
import { systemZone } from "../ui/TimeZoneSelect";
import { type PassTarget, type Route, type Toast, getState, putDashTurn, putTurn, set, tabKey } from "./store";

let toastId = 0;
export function toast(text: string, kind: Toast["kind"] = "info", action?: Toast["action"]): void {
  const id = ++toastId;
  // одинаковое уведомление заменяет прежнее, на экране не больше двух: иначе они закрывают плитки
  set((s) => ({ toasts: [...s.toasts.filter((x) => x.text !== text), { id, text, kind, ...(action ? { action } : {}) }].slice(-2) }));
  setTimeout(() => set((s) => ({ toasts: s.toasts.filter((x) => x.id !== id) })), kind === "error" || action ? 8000 : 4200);
}
export function dismissToast(id: number): void {
  set((s) => ({ toasts: s.toasts.filter((x) => x.id !== id) }));
}

export function applySettings(s: Settings): void {
  setLang(s.language);
  applyStyle(s);
  void setZoom(s.zoom ?? 100);
}

const waiters = new Map<string, { ok: () => void; fail: (e: RpcError) => void }>();
const finished = new Map<string, RpcError | null>();

/** Ждать окончания задания. Отказ приходит как CoreError. */
export function waitJob(job: string): Promise<void> {
  if (finished.has(job)) {
    const e = finished.get(job);
    return e ? Promise.reject(new CoreError(e)) : Promise.resolve();
  }
  return new Promise((ok, fail) => waiters.set(job, { ok, fail: (e) => fail(new CoreError(e)) }));
}

/** Новая плитка сразу с числом: считается только она, остальные плитки и даты дашборда не меняются. Не вышло — причина видна на самой плитке. */
export async function calcTile(project: string, dashboard: string, tile: string): Promise<void> {
  set((s) => ({ calcTiles: { ...s.calcTiles, [tile]: true } }));
  try {
    const { job } = await call("dashboard.refresh", { project, dashboard, tiles: [tile] });
    await waitJob(job);
  } catch { /* плитка останется с кнопкой «Обновить» или со своей ошибкой */ }
  finally { set((s) => { const c = { ...s.calcTiles }; delete c[tile]; return { calcTiles: c }; }); }
}

let refreshTimer: number | undefined;
export function scheduleRefresh(): void {
  clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(() => void refreshAll(), 120);
}

export async function refreshAll(): Promise<void> {
  const s = getState();
  if (!s.project) return;
  try {
    const p = await call("project.get", { project: s.project.path });
    set({ project: p });
    const r = getState().route;
    if (r.name === "analysis") await loadAnalysis(r.id);
    if (r.name === "dashboard") await loadDashboard(r.id);
  } catch (e) {
    handleError(e);
  }
}

export function setModel(model: ModelStatus): void {
  set((s) => (s.info ? { info: { ...s.info, model } } : {}));
}

/** Что происходит в разговоре: отметка на вкладке и уведомление, если окно не на виду. Повторы того же состояния молчат. */
const told = new Map<string, string>();
function talkNews(e: Extract<CoreEvent, { type: "agent.turn" }>): void {
  const st = getState(), { turn } = e;
  if (told.get(turn.id) === turn.status) return;
  const first = !told.has(turn.id);
  told.set(turn.id, turn.status);
  const live = turn.status === "running" || turn.status === "waiting";
  if (st.project?.path === e.project) {
    const key = turn.dashboard ? tabKey("dashboard", turn.dashboard) : tabKey("analysis", e.analysis);
    set((s) => { const x = { ...s.talks }; if (turn.status === "running") x[key] = "run"; else if (turn.status === "waiting") x[key] = "wait"; else if (turn.status === "stopped") delete x[key]; else x[key] = "ready"; return { talks: x }; });
  }
  if ((first && !live) || turn.status === "running" || turn.status === "stopped") return; // старый законченный ответ — не новость
  if (st.info?.settings.notify === false || (document.visibilityState === "visible" && document.hasFocus())) return;
  notify(t(turn.status === "waiting" ? "nt.wait" : turn.status === "error" || turn.status === "limit" ? "nt.fail" : "nt.ready"), t("nt.body")); // ни вопроса, ни чисел
}

function onCore(e: CoreEvent): void {
  const s = getState();
  switch (e.type) {
    case "job.progress":
      set((st) => ({ jobs: { ...st.jobs, [e.job]: { id: e.job, done: e.done, total: e.total, text: e.text, finished: false } } }));
      break;
    case "job.done": {
      set((st) => ({ jobs: { ...st.jobs, [e.job]: { ...(st.jobs[e.job] ?? { id: e.job, done: 0, total: null, text: "" }), finished: true, error: e.error } } }));
      finished.set(e.job, e.error ?? null);
      const w = waiters.get(e.job);
      if (w) { waiters.delete(e.job); if (e.error) w.fail(e.error); else w.ok(); }
      break;
    }
    case "project.changed":
      if (s.project?.path === e.project) scheduleRefresh();
      break;
    case "knowledge.changed":
      if (s.project?.path === e.project) scheduleRefresh();
      break;
    case "step.changed": {
      const a = s.analyses[e.analysis];
      if (a && s.project?.path === e.project) {
        const steps = a.steps.some((x) => x.id === e.step.id) ? a.steps.map((x) => (x.id === e.step.id ? e.step : x)) : [...a.steps, e.step];
        set({ analyses: { ...s.analyses, [e.analysis]: { ...a, steps } } });
      }
      break;
    }
    case "dashboard.changed":
      if (s.project?.path === e.project) void loadDashboard(e.dashboard);
      break;
    case "agent.turn": {
      const a = s.analyses[e.analysis];
      talkNews(e);
      if (e.turn.dashboard) putDashTurn(e.project, e.turn);
      else if (a) set({ analyses: { ...s.analyses, [e.analysis]: putTurn(a, e.turn) } });
      if (e.turn.status !== "running") set((st) => { const d = { ...st.drafts }; delete d[e.turn.id]; return { drafts: d }; });
      break;
    }
    case "agent.text":
      set((st) => ({ drafts: { ...st.drafts, [e.turn]: e.text } }));
      break;
    case "budget.warning":
      toast(t("budget.warning", { scope: e.scope === "turn" ? t("budget.turn") : t("budget.month"), spent: e.spent, limit: e.limit }), "error");
      break;
    case "core.stopped":
      set({ coreStopped: e.reason || "stopped" });
      reportClient("core", "CoreStopped", "core.stopped"); // причина текстом не уходит
      // после перезапуска ядра все задания прерваны: событие job.done для них не придёт
      for (const [job, w] of [...waiters]) { waiters.delete(job); w.fail({ code: "interrupted", message: t("err.interrupted") }); }
      break;
  }
}

let booted = false;
export async function boot(): Promise<void> {
  if (booted) return;
  booted = true;
  try {
    const tr = await initClient();
    onEvent(onCore);
    set({ tauri: tr.name === "tauri" });
    const info = await call("app.info", {});
    applySettings(info.settings);
    set({ info, phase: "ready" });
  } catch (e) {
    set({ phase: "fatal", fatal: toRpcError(e) });
  }
}

export async function reconnectCore(): Promise<void> {
  const path = getState().project?.path;
  const was = getState().route; // после перезапуска человек возвращается на тот же экран
  try {
    await restartCore();
    set({ coreStopped: null });
    const info = await call("app.info", {});
    flushClientReports();
    set({ info });
    if (path && (await openProjectNow(path)) && was.name !== "start" && was.name !== "new" && was.name !== "home") forceGo(was);
  } catch (e) {
    handleError(e);
  }
}

export function handleError(e: unknown): RpcError {
  const rpc = toRpcError(e);
  if (rpc.code === "canceled") return rpc;
  toast(rpc.message, "error");
  return rpc;
}

/** Что не сохранено на экране, с которого уходят: открытые правки, неудавшиеся сохранения запроса и параметров, мастер нового проекта. */
export function unsavedNow(): string[] {
  const st = getState();
  const out = [...dirtyLabels()];
  if (st.route.name === "analysis" && st.project) out.push(...saves.failures(analysisKey(st.project.path, st.route.id), isBlocking).map((f) => f.label));
  if (st.route.name === "new" && st.wizardDirty) out.push(t("close.dirty.wizard"));
  return [...new Set(out)];
}

/** Есть несохранённое: показываем вопрос и ждём решения. true: действие отложено до ответа «Уйти без сохранения». */
export function askBeforeLeaving(action: () => void): boolean {
  const what = unsavedNow();
  if (what.length === 0) return false;
  set({ leaveAsk: { what, action } });
  return true;
}

const sameScreen = (a: Route, b: Route): boolean => a.name === b.name && (a.name === "analysis" || a.name === "dashboard" ? a.id === (b as { id: string }).id : true);

export function go(route: Route): void {
  // уход с экрана, где что-то не сохранено (открытая правка, запрос, параметры, мастер): сначала спрашиваем
  if (!sameScreen(getState().route, route) && askBeforeLeaving(() => forceGo(route))) return;
  forceGo(route);
}

export function forceGo(route: Route): void {
  set((s) => ({ route, passport: null, attach: route.name === "analysis" && s.attach?.analysis === route.id ? s.attach : null }));
  const el = document.getElementById("main");
  if (el) el.scrollTop = 0;
  if (route.name === "analysis") void loadAnalysis(route.id);
  if (route.name === "dashboard") void loadDashboard(route.id);
  setTimeout(() => document.getElementById("main")?.focus({ preventScroll: true }), 0);
}

export async function refreshInfo(): Promise<void> {
  set({ info: await call("app.info", {}) });
}

export async function openProject(path: string): Promise<boolean> {
  if (askBeforeLeaving(() => void openProjectNow(path))) return false;
  return openProjectNow(path);
}

async function openProjectNow(path: string): Promise<boolean> {
  try {
    const project = await call("project.open", { path });
    set({ project, analyses: {}, dashboards: {}, passport: null, drafts: {} });
    forceGo({ name: "home" });
    return true;
  } catch (e) {
    handleError(e);
    await refreshInfo().catch(() => {});
    return false;
  }
}

/** Учебный проект открывается сразу; данные догружает задание: этап виден из job.progress.text, после job.done проект перечитывается. Повтор догружает недостающее. */
export async function loadDemo(): Promise<boolean> {
  try {
    const { job, ...project } = await call("project.demo", { timezone: systemZone() });
    set({ project, analyses: {}, dashboards: {}, passport: null, demoJob: job });
    if (job) {
      void waitJob(job).catch((e) => handleError(e)).then(async () => {
        try { putProject(await call("project.get", { project: project.path })); set({ analyses: {}, dashboards: {} }); } catch (e) { handleError(e); }
        set({ demoJob: null });
      });
    }
    return true;
  } catch (e) {
    handleError(e);
    return false;
  }
}

export async function openDemo(): Promise<void> {
  const now = async () => { if (await loadDemo()) forceGo({ name: "home" }); };
  if (askBeforeLeaving(() => void now())) return;
  await now();
}

export function closeProject(): void {
  if (askBeforeLeaving(closeProjectNow)) return;
  closeProjectNow();
}

function closeProjectNow(): void {
  set({ project: null, passport: null });
  void refreshInfo().catch(() => {});
  forceGo({ name: "start" });
}

export async function loadAnalysis(id: string): Promise<Analysis | null> {
  const p = getState().project;
  if (!p) return null;
  try {
    const a = await call("analysis.get", { project: p.path, analysis: id });
    set((s) => ({ analyses: { ...s.analyses, [id]: a } }));
    return a;
  } catch (e) {
    handleError(e);
    return null;
  }
}
export function putAnalysis(a: Analysis): void {
  set((s) => ({ analyses: { ...s.analyses, [a.id]: a } }));
}
export async function loadDashboard(id: string): Promise<Dashboard | null> {
  const p = getState().project;
  if (!p) return null;
  try {
    const d = await call("dashboard.get", { project: p.path, dashboard: id });
    set((s) => ({ dashboards: { ...s.dashboards, [id]: d } }));
    return d;
  } catch (e) {
    handleError(e);
    return null;
  }
}
/** Пересчитать затронутое: устаревшие шаги анализов и плитки дашбордов. Вызывается только по кнопке человека.
 *  Одна неудача не останавливает остальные, но и не прячется: true — только если пересчитано всё. */
export async function recalcAffected(): Promise<boolean> {
  const p = getState().project;
  if (!p) return false;
  const failed: unknown[] = [];
  for (const card of p.analyses.filter((x) => x.stale)) {
    const { job } = await call("step.run", { project: p.path, analysis: card.id });
    await waitJob(job).catch((e: unknown) => { failed.push(e); });
  }
  for (const d of p.dashboards.filter((x) => x.stale)) {
    const { job } = await call("dashboard.refresh", { project: p.path, dashboard: d.id });
    await waitJob(job).catch((e: unknown) => { failed.push(e); });
  }
  set({ analyses: {}, dashboards: {} });
  putProject(await call("project.get", { project: p.path }));
  if (failed.length > 0) handleError(failed[0]);
  return failed.length === 0;
}

export function putProject(p: Project): void {
  set({ project: p });
}

export function openPassport(target: PassTarget): void {
  showPanel("R"); // паспорт открывается, даже если правая панель была спрятана
  // окно узкое и рядом с серединой места нет: убираем левую панель, чтобы паспорт поместился
  const w = document.getElementById("win")?.clientWidth || window.innerWidth, pn = getPanels();
  if (!pn.hL && w - pn.L - MIN_MID < LIM.R[0]) hidePanel("L");
  set({ passport: target });
}
export function closePassport(): void {
  const el = document.activeElement as HTMLElement | null;
  set({ passport: null });
  void el;
}

export async function setSettings(patch: Partial<Settings>): Promise<void> {
  try {
    // настройки программы идут по одной, ответ на старое не перетирает новое
    await saves.run("app:settings", "settings", async () => {
      const s = await call("app.settings", patch);
      if (saves.pending("app:settings") <= 1) {
        applySettings(s);
        set((st) => ({ info: st.info ? { ...st.info, settings: s } : st.info }));
      }
    });
  } catch (e) {
    handleError(e);
  }
}

/**
 * Перед закрытием программы: дописать то, что сохраняется при уходе из поля (Alt+F4 фокус не снимает), дождаться сохранений.
 * Возвращает названия того, что не сохранилось; пусто — закрывать можно.
 */
export async function prepareClose(ms = 10_000): Promise<string[]> {
  flushAll(); // настройка графика, ждущая задержки, уходит в очередь до ожидания очереди
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  await new Promise((r) => setTimeout(r, 0));
  const all = await saves.allIdle(ms);
  const lost = saves.allFailures(isBlocking).map((f) => f.label);
  // то, что живёт только в открытом поле (явное сохранение), период, который нельзя отправить, мастер нового проекта
  lost.push(...dirtyLabels());
  if (drafts.keys().some((k) => k.startsWith("params:") && periodProblem(drafts.get(k, []))) || drafts.keys().some((k) => k.startsWith("dash:") && periodProblem((drafts.get(k, { params: [] }) as { params: Param[] }).params))) lost.push(t("save.period"));
  if (getState().wizardDirty) lost.push(t("close.dirty.wizard"));
  return all ? lost : [...lost, t("close.pending")];
}

/** Можно ли закрыть окно программы: нет несохранённого запроса, параметров или плиток. Оболочка зовёт её из onCloseRequested и об очереди ничего не знает. */
export function canCloseWindow(): boolean {
  return !saves.anyBlocking() && dirtyLabels().length === 0 && !hasPendingFlush();
}

export async function undo(): Promise<void> {
  const p = getState().project;
  if (!p) return;
  try { set({ project: await call("edit.undo", { project: p.path }) }); await refreshAll(); toast(t("toast.undone")); } catch (e) { handleError(e); }
}
export async function redo(): Promise<void> {
  const p = getState().project;
  if (!p) return;
  try { set({ project: await call("edit.redo", { project: p.path }) }); await refreshAll(); toast(t("toast.redone")); } catch (e) { handleError(e); }
}

// Простое состояние окна: один объект, подписка через useSyncExternalStore. Без тяжёлых библиотек.
import { useSyncExternalStore } from "react";
import type { TabRef } from "../lib/tabs";
import type { Analysis, AppInfo, Cell, Dashboard, Project, RpcError, TableRef, Turn } from "../api/types";

export type Route =
  | { name: "start" }
  | { name: "new"; into?: string; nonce?: number; stage?: "db" }
  | { name: "settings" }
  | { name: "home" }
  | { name: "analysis"; id: string; step?: string; tab?: "chart" | "table" | "sql" }
  | { name: "sources" }
  | { name: "knowledge" }
  | { name: "dashboard"; id: string }
  | { name: "journal" }
  | { name: "guide" }
  | { name: "export"; what: { analysis?: string; dashboard?: string } };

/** Ровно одно из key (ссылка из текста) и row (щелчок в таблице или графике: номер строки в исходном результате). */
export interface PassTarget { ref: string; column: string; key?: Record<string, Cell>; row?: number; label?: string }
export interface Toast { id: number; text: string; kind: "info" | "error" | "ok"; action?: { label: string; run: () => void } }
export interface Job { id: string; done: number; total: number | null; text: string; finished: boolean; error?: RpcError }

export interface AppState {
  phase: "boot" | "ready" | "fatal";
  fatal: RpcError | null;
  coreStopped: string | null;
  info: AppInfo | null;
  project: Project | null;
  route: Route;
  analyses: Record<string, Analysis>;
  dashboards: Record<string, Dashboard>;
  chats: Record<string, Turn[]>; // разговоры на дашбордах, ключ chatKey
  drafts: Record<string, string>; // черновик ответа агента по номеру хода
  passport: PassTarget | null;
  demoJob: string | null; // идёт догрузка учебных данных (project.demo вернул job)
  leaveAsk: { what: string[]; action: () => void } | null; // человек уходит с экрана или проекта с несохранённым: ждём решения
  wizardDirty: boolean; // на экране нового проекта есть ответы или правки
  attach: { analysis: string; step: string; title: string } | null; // шаг, приложенный к следующему вопросу агенту
  rightKind: string | null; // вид правой панели на этом экране; null — панели нет
  ask: TableRef[] | null; // «Спросить» у таблицы: начало проекта открывается с этим выбором и курсором в поле
  calcTiles: Record<string, true>; // только что добавленные плитки, которые сейчас считаются
  building: Record<string, string>; // дашборд, который сейчас собирается → задание расчёта его плиток
  cmd: boolean;
  talks: Record<string, "run" | "wait" | "ready">; // разговоры, где что-то происходит, ключ tabKey: видно на вкладке
  closing: TabRef | null; // вкладка закрывается: исчезнет, когда экран сменится
  filesIn: { paths: string[]; to: string | null } | null; // файлы, брошенные в окно; to — поле вопроса, которому они нужны
  setSec: string | null; // к какому разделу настроек перейти при открытии
  addPick: { to: string; refs: TableRef[] } | null; // добавленные файлы: их выбор забирает поле вопроса
  toasts: Toast[];
  jobs: Record<string, Job>;
  tauri: boolean;
  maximized: boolean;
}

const initial: AppState = {
  phase: "boot", fatal: null, coreStopped: null, info: null, project: null, route: { name: "start" },
  analyses: {}, dashboards: {}, chats: {}, drafts: {}, passport: null, wizardDirty: false, leaveAsk: null, demoJob: null, attach: null, rightKind: null, ask: null, building: {}, calcTiles: {}, cmd: false, talks: {}, closing: null, filesIn: null, addPick: null, setSec: null, toasts: [], jobs: {}, tauri: typeof window !== "undefined" && "__TAURI_INTERNALS__" in window, maximized: false,
};

let state: AppState = initial;
const subs = new Set<() => void>();

export const getState = (): AppState => state;
export function set(patch: Partial<AppState> | ((s: AppState) => Partial<AppState>)): void {
  const p = typeof patch === "function" ? patch(state) : patch;
  state = { ...state, ...p };
  subs.forEach((f) => f());
}
export function subscribe(f: () => void): () => void {
  subs.add(f);
  return () => subs.delete(f);
}
export function useStore<T>(sel: (s: AppState) => T): T {
  return useSyncExternalStore(subscribe, () => sel(state));
}

export const tabKey = (kind: "analysis" | "dashboard", id: string): string => `${kind}:${id}`;
export const chatKey = (project: string, dashboard: string): string => `${project}|${dashboard}`;
export function putDashTurn(project: string, turn: Turn): void {
  const k = chatKey(project, turn.dashboard ?? "");
  set((s) => { const cur = s.chats[k] ?? []; return { chats: { ...s.chats, [k]: cur.some((x) => x.id === turn.id) ? cur.map((x) => (x.id === turn.id ? turn : x)) : [...cur, turn] } }; });
}

export function putTurn(analysis: Analysis, turn: Turn): Analysis {
  const i = analysis.conversation.findIndex((t) => t.id === turn.id);
  const conversation = i < 0 ? [...analysis.conversation, turn] : analysis.conversation.map((t, k) => (k === i ? turn : t));
  return { ...analysis, conversation };
}

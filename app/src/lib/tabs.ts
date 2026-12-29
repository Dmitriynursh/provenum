// Вкладки открытых анализов и дашбордов: у каждого проекта свой список, переживает перезапуск.
import { useSyncExternalStore } from "react";

export interface TabRef { kind: "analysis" | "dashboard"; id: string }
export const MAX_TABS = 12;
const KEY = "provenum.tabs.v1";
type All = Record<string, TabRef[]>;

function load(): All {
  try {
    const j = JSON.parse(localStorage.getItem(KEY) || "{}") as All;
    const out: All = {};
    for (const [p, list] of Object.entries(j)) if (Array.isArray(list)) out[p] = list.filter((x) => (x?.kind === "analysis" || x?.kind === "dashboard") && typeof x.id === "string").slice(-MAX_TABS);
    return out;
  } catch { return {}; }
}
let all: All = load();
const NONE: TabRef[] = [];
const subs = new Set<() => void>();
function put(project: string, list: TabRef[]): void {
  all = { ...all, [project]: list };
  try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* помним до закрытия окна */ }
  subs.forEach((f) => f());
}
export const sameTab = (a: TabRef, b: TabRef): boolean => a.kind === b.kind && a.id === b.id;
export const tabsOf = (project: string): TabRef[] => all[project] ?? NONE;
export function useTabs(project: string): TabRef[] {
  return useSyncExternalStore((cb) => { subs.add(cb); return () => subs.delete(cb); }, () => tabsOf(project));
}
/** Открыли анализ или дашборд: вкладка появляется справа; лишней уходит самая давняя. */
export function openTab(project: string, tab: TabRef): void {
  const cur = tabsOf(project);
  if (!cur.some((x) => sameTab(x, tab))) put(project, [...cur, tab].slice(-MAX_TABS));
}
/** Закрыть. Возвращает соседнюю вкладку: на неё переходят, если закрыли открытую. */
export function closeTab(project: string, tab: TabRef): TabRef | null {
  const cur = tabsOf(project), i = cur.findIndex((x) => sameTab(x, tab));
  if (i < 0) return null;
  const next = cur.filter((_, k) => k !== i);
  put(project, next);
  return next[i] ?? next[i - 1] ?? null;
}
/** Удалённые анализы и дашборды из вкладок уходят. */
export function pruneTabs(project: string, alive: (t: TabRef) => boolean): void {
  const cur = tabsOf(project), next = cur.filter(alive);
  if (next.length !== cur.length) put(project, next);
}
/** Соседняя по кругу: dir 1 — вправо, -1 — влево. */
export function stepTab(list: TabRef[], now: TabRef | null, dir: 1 | -1): TabRef | null {
  if (!list.length) return null;
  const i = now ? list.findIndex((x) => sameTab(x, now)) : -1;
  if (i < 0) return dir === 1 ? list[0]! : list[list.length - 1]!;
  return list[(i + dir + list.length) % list.length]!;
}
export function resetTabs(): void { all = {}; subs.forEach((f) => f()); }

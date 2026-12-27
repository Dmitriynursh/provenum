// Левая и правая панели: ширина, скрытость, запоминание. Хранилище браузера может быть закрыто: тогда помним до закрытия окна.
import { useSyncExternalStore } from "react";

export type Side = "L" | "R";
/** [не уже, не шире, обычная ширина] */
export const LIM: Record<Side, [number, number, number]> = { L: [168, 380, 212], R: [280, 720, 340] };
/** Обычная ширина правой панели по виду. */
export const R_DEFAULT: Record<string, number> = { talk: 340, passport: 372, src: 356, jour: 420, cfg: 340 };
/** Середина (всё, что слева от правой панели, кроме левой) не уже этого. */
export const MIN_MID = 460;
/** Середина по видам правой панели: экран с тремя столбцами (источники) просит больше. */
export const minMid = (kind: string | null): number => (kind === "src" ? 560 : MIN_MID);
/** На сколько надо дотянуть за нижний предел, чтобы панель спряталась. */
export const HIDE_PULL = 70;
export const STEP = 16;

export interface PanelState { L: number; hL: boolean; hR: boolean; R: Record<string, number> }

const KEY = "provenum.panels.v2";
const blank = (): PanelState => ({ L: LIM.L[2], hL: false, hR: false, R: {} });

function load(): PanelState {
  const s = blank();
  try {
    const j = JSON.parse(localStorage.getItem(KEY) || "{}") as Partial<PanelState>;
    if (typeof j.L === "number") s.L = clamp("L", j.L);
    s.hL = !!j.hL; s.hR = !!j.hR;
    if (j.R && typeof j.R === "object") for (const [k, v] of Object.entries(j.R)) if (typeof v === "number") s.R[k] = clamp("R", v);
  } catch { /* хранилище недоступно или испорчено: берём обычные значения */ }
  return s;
}
function save(): void { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* помним до закрытия окна */ } }

export const clamp = (side: Side, v: number): number => Math.round(Math.max(LIM[side][0], Math.min(LIM[side][1], v)));

/**
 * Куда встанет панель, если её потянули до ширины v. winW — ширина окна, other — ширина другой панели (0, если скрыта).
 * Слишком узко: панель прячется; слишком широко: упирается в верхний предел или в середину 460.
 */
export function fit(side: Side, v: number, winW: number, other: number, mid = MIN_MID): { hide: boolean; width: number } {
  const [lo, hi] = LIM[side];
  if (v < lo - HIDE_PULL) return { hide: true, width: lo };
  const free = winW - mid - other;
  return { hide: false, width: Math.round(Math.max(lo, Math.min(hi, free, v))) };
}

let state: PanelState = load();
const subs = new Set<() => void>();
const emit = () => { state = { ...state, R: { ...state.R } }; save(); subs.forEach((f) => f()); };

export const getPanels = (): PanelState => state;
export function usePanels(): PanelState { return useSyncExternalStore((cb) => { subs.add(cb); return () => subs.delete(cb); }, () => state); }
/** Только для проверок: сбросить память. */
export function resetPanels(): void { state = blank(); subs.forEach((f) => f()); }

export const rWidth = (key: string): number => state.R[key] ?? R_DEFAULT[key] ?? LIM.R[2];
export const lWidth = (): number => state.L;

/** Тянуть: winW — ширина окна, rkey — вид правой панели. Возвращает, спряталась ли панель. */
export function resize(side: Side, rkey: string, v: number, winW: number, rightShown: boolean): boolean {
  const other = side === "L" ? (rightShown && !state.hR ? rWidth(rkey) : 0) : state.hL ? 0 : state.L;
  const r = fit(side, v, winW, other, minMid(rkey));
  if (r.hide) { if (side === "L") state.hL = true; else state.hR = true; }
  else { if (side === "L") { state.hL = false; state.L = r.width; } else { state.hR = false; state.R[rkey] = r.width; } }
  emit();
  return r.hide;
}
/** Вернуть запомненную ширину, не трогая скрытость (отпустили панель, дотянутую до упора). */
export function setStored(side: Side, rkey: string, w: number): void { if (side === "L") state.L = clamp("L", w); else state.R[rkey] = clamp("R", w); emit(); }
/** Двойной щелчок: обычная ширина. */
export function resetWidth(side: Side, rkey: string): void {
  if (side === "L") { state.L = LIM.L[2]; state.hL = false; } else { state.R[rkey] = R_DEFAULT[rkey] ?? LIM.R[2]; state.hR = false; }
  emit();
}
export function toggle(side: Side): void { if (side === "L") state.hL = !state.hL; else state.hR = !state.hR; emit(); }
export function show(side: Side): void { if (side === "L") state.hL = false; else state.hR = false; emit(); }
export function hide(side: Side): void { if (side === "L") state.hL = true; else state.hR = true; emit(); }
/** Окно стало уже: втискиваем обе панели обратно, не трогая скрытость. */
export function refit(winW: number, rkey: string, rightShown: boolean): void {
  const l = state.hL ? 0 : state.L, r = rightShown && !state.hR ? rWidth(rkey) : 0;
  let nl = state.L, nr = rWidth(rkey);
  if (winW - l - r < MIN_MID) {
    if (r) nr = Math.max(LIM.R[0], winW - MIN_MID - l);
    if (winW - l - (r ? nr : 0) < MIN_MID && l) nl = Math.max(LIM.L[0], winW - MIN_MID - (r ? nr : 0));
  }
  if (nl !== state.L || (rightShown && nr !== rWidth(rkey))) { state.L = nl; if (rightShown) state.R[rkey] = nr; emit(); }
}

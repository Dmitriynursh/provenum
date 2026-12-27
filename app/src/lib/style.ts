// Стили программы (0.5.0): «Сигнал», «Ночь», «Полоса». Цвета рядов каждого стиля — в lib/look.ts, поверхности и шрифты — в styles.css.
import type { Settings } from "../api/types";

export type StyleId = "signal" | "night" | "polosa";
export const STYLES: StyleId[] = ["signal", "night", "polosa"];
/** hero — главная плитка «Сигнала»: светлые ряды на сплошном синем. */
export type ChartTheme = StyleId | "hero";
export const isDark = (s: ChartTheme): boolean => s === "night";

const systemDark = (): boolean => typeof matchMedia !== "undefined" && matchMedia("(prefers-color-scheme:dark)").matches;

/** Выбранный стиль. Настройки прежних версий знали только светлую и тёмную тему. */
export const chosenStyle = (s: Partial<Settings> | undefined): StyleId => s?.style ?? (s?.theme === "dark" ? "night" : "signal");
/** Стиль на экране: при включённом переключателе тёмная тема Windows включает «Ночь», светлая возвращает выбранный. */
export const effectiveStyle = (s: Partial<Settings> | undefined, dark = systemDark()): StyleId => ((s?.followDark ?? s?.theme === "system") && dark ? "night" : chosenStyle(s));

export function applyStyle(s: Partial<Settings> | undefined): void {
  const st = effectiveStyle(s), r = document.documentElement;
  if (r.dataset.style === st) return;
  r.dataset.style = st;
  dispatchEvent(new Event("provenum-style")); // открытые графики перерисовываются: холст сам переменные страницы не читает
}
/** Стиль, как его видит страница сейчас: от него зависит набор цветов рядов. */
export function currentStyle(): StyleId {
  const s = document.documentElement.dataset.style;
  return s === "night" || s === "polosa" || s === "signal" ? s : effectiveStyle(undefined);
}

const DAY = "provenum.day";
/** Кнопка с луной: «Ночь» и обратно к последнему светлому стилю. Явный выбор важнее темы Windows. */
export function toggledStyle(s: Partial<Settings> | undefined): Pick<Settings, "style" | "followDark"> {
  const now = effectiveStyle(s);
  try {
    if (now !== "night") { localStorage.setItem(DAY, now); return { style: "night", followDark: false }; }
    const day = localStorage.getItem(DAY);
    return { style: chosenStyle(s) !== "night" ? chosenStyle(s) : day === "polosa" ? "polosa" : "signal", followDark: false };
  } catch { return { style: now === "night" ? "signal" : "night", followDark: false }; }
}

export const ZOOMS = [80, 90, 100, 110, 125, 150] as const;
export const nextZoom = (cur: number, dir: 1 | -1): number => (dir > 0 ? ZOOMS.find((z) => z > cur) : [...ZOOMS].reverse().find((z) => z < cur)) ?? cur;

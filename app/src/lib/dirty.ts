import { useEffect } from "react";

/**
 * Правки, которые живут только в поле на экране и сохраняются явной кнопкой (текст заметки, переименование, свой ответ на вопрос).
 * Пока они открыты и изменены, закрытие программы спрашивает: иначе они пропали бы молча.
 */
const open = new Map<string, string>();

export function dirtyLabels(): string[] { return [...open.values()]; }
/**
 * Правки, которые уже введены, но ещё ждут короткой задержки перед отправкой (панель настройки графика): их надо отправить сразу,
 * когда закрывают программу или уходят с экрана, иначе они пропали бы. Каждая записывает сюда свою функцию отправки.
 */
const flushers = new Map<string, () => void>();
export const registerFlush = (id: string, fn: () => void): void => { flushers.set(id, fn); };
export const unregisterFlush = (id: string): void => { flushers.delete(id); };
export const hasPendingFlush = (): boolean => flushers.size > 0;
/** Отправить всё, что ждёт задержки: правка попадает в очередь сохранений, а её дожидается prepareClose. */
export function flushAll(): void { for (const fn of [...flushers.values()]) fn(); }

/** Человек решил уйти без сохранения: открытые правки сняты с учёта. */
export function clearDirty(): void { open.clear(); }

/** Зарегистрировать правку, пока `active`. Снимается при сохранении, отмене и уходе с экрана. */
export function useDirty(id: string, label: string, active: boolean): void {
  useEffect(() => {
    if (!active) return;
    open.set(id, label);
    return () => { open.delete(id); };
  }, [id, label, active]);
}

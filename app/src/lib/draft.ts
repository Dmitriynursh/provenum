import { useSyncExternalStore } from "react";

/**
 * Черновики правок. Правка строится поверх последнего введённого значения (функция от текущего черновика), а не поверх последнего прочитанного
 * из службы: черновик обновляется сразу и живёт, пока есть несохранённое. Перечитывание анализа или дашборда его не перетирает.
 */
export class Drafts {
  private m = new Map<string, unknown>();
  private subs = new Set<() => void>();
  private ver = 0;

  get<T>(key: string, stored: T): T { return this.m.has(key) ? (this.m.get(key) as T) : stored; }
  has(key: string): boolean { return this.m.has(key); }
  keys(): string[] { return [...this.m.keys()]; }

  /** Применить правку к текущему черновику (если его нет, к сохранённому) и запомнить результат. */
  edit<T>(key: string, stored: T, fn: (cur: T) => T): T {
    const next = fn(this.get(key, stored));
    this.m.set(key, next);
    this.bump();
    return next;
  }

  clear(key: string): void { if (this.m.delete(key)) this.bump(); }
  /** Снять черновик, только если он всё ещё тот, что ушёл на сохранение: за это время человек мог ввести новое. */
  clearIf(key: string, sent: unknown): void { if (this.m.get(key) === sent) this.clear(key); }

  private bump(): void { this.ver++; this.subs.forEach((s) => s()); }
  subscribe = (cb: () => void): (() => void) => { this.subs.add(cb); return () => { this.subs.delete(cb); }; };
  version = (): number => this.ver;
}

export const drafts = new Drafts();

/** Значение для показа: черновик, если он есть, иначе сохранённое. Перерисовка при изменении черновиков. */
export function useDraft<T>(key: string, stored: T): T {
  useSyncExternalStore(drafts.subscribe, drafts.version);
  return drafts.get(key, stored);
}

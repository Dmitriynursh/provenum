/**
 * Одно создание на всех: повторные и одновременные вызовы получают тот же результат,
 * пока создание не удалось. После отказа следующий вызов пробует снова.
 * Так проект не создаётся дважды: ни от повторного щелчка, ни после отказа службы на первом ответе.
 */
export function once<T>(make: () => Promise<T | null>): { get: () => Promise<T | null>; value: () => T | null } {
  let done: T | null = null;
  let pending: Promise<T | null> | null = null;
  return {
    value: () => done,
    get: () => {
      if (done !== null) return Promise.resolve(done);
      pending ??= make().then(
        (v) => { done = v; pending = null; return v; },
        (e) => { pending = null; throw e; },
      );
      return pending;
    },
  };
}

/** Только последний запрос: медленный ответ на прежний запрос не затирает более свежий. */
export function latestOnly(): { next: () => number; isCurrent: (n: number) => boolean } {
  let n = 0;
  return { next: () => ++n, isCurrent: (k) => k === n };
}

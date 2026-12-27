/**
 * Очередь сохранений: на каждый ключ (анализ, дашборд) задания идут по одному, в порядке постановки, поэтому последнее значение побеждает.
 * `pending` говорит, есть ли за этим заданием более новые: тогда ответ на старое не надо показывать в окне.
 * Неудачи ведём по частям (step:<id>, params, title, tile:<id> и т. п.): признак снимает только успех той же части или откат окна к сохранённому значению.
 */
export interface Failure { part: string; label: string; retry: () => Promise<unknown> }

export class SaveQueue {
  private tails = new Map<string, Promise<unknown>>();
  private count = new Map<string, number>();
  private fails = new Map<string, Map<string, Failure>>();
  private subs = new Set<() => void>();
  private ver = 0;

  /** label — что называть человеку, если не сохранилось («запрос «Выручка»»). */
  run<T>(key: string, part: string, task: () => Promise<T>, label = part): Promise<T> {
    this.count.set(key, (this.count.get(key) ?? 0) + 1);
    const prev = this.tails.get(key) ?? Promise.resolve();
    const retry = () => this.run(key, part, task, label);
    const mine = prev.then(task, task).then(
      (v) => { this.done(key); this.setFail(key, part, null); return v; },
      (e) => { this.done(key); this.setFail(key, part, { part, label, retry }); throw e; },
    );
    this.tails.set(key, mine.catch(() => {}));
    return mine;
  }

  private done(key: string): void { this.count.set(key, (this.count.get(key) ?? 1) - 1); }

  private setFail(key: string, part: string, f: Failure | null): void {
    const m = this.fails.get(key) ?? new Map<string, Failure>();
    if (f) m.set(part, f); else m.delete(part);
    this.fails.set(key, m);
    this.ver++; this.subs.forEach((s) => s());
  }

  /** Сколько заданий в очереди и в работе (включая выполняющееся). */
  pending(key: string): number { return this.count.get(key) ?? 0; }

  /** Дождаться, пока очередь опустеет. */
  async idle(key: string): Promise<void> {
    let t: Promise<unknown> | undefined;
    while ((t = this.tails.get(key)) && this.pending(key) > 0) await t;
  }

  /** Дождаться всех очередей. false: за отведённое время не успели. */
  async allIdle(ms: number): Promise<boolean> {
    let late: ReturnType<typeof setTimeout> | undefined;
    const limit = new Promise<false>((r) => { late = setTimeout(() => r(false), ms); });
    // пока ждали, могло встать новое задание: повторяем, пока очереди не опустеют разом
    const work = (async () => { do { await Promise.all([...this.tails.keys()].map((k) => this.idle(k))); } while ([...this.count.values()].some((n) => n > 0)); return true as const; })();
    try { return await Promise.race([work, limit]); } finally { clearTimeout(late); }
  }
  allFailures(filter: (part: string) => boolean = () => true): Failure[] { return [...this.fails.keys()].flatMap((k) => this.failures(k, filter)); }

  /** Несохранённые части; filter оставляет те, что нужны (для расчёта: запросы и параметры). */
  failures(key: string, filter: (part: string) => boolean = () => true): Failure[] {
    return [...(this.fails.get(key)?.values() ?? [])].filter((f) => filter(f.part));
  }

  /** Откат окна к сохранённому значению снимает признак. */
  clear(key: string, part: string): void { if (this.fails.get(key)?.has(part)) this.setFail(key, part, null); }
  clearAll(key: string): void { this.fails.delete(key); this.ver++; this.subs.forEach((s) => s()); }

  /** Повторить сохранение неудавшихся частей. Возвращает, всё ли получилось. */
  async retry(key: string, filter?: (part: string) => boolean): Promise<boolean> {
    const list = this.failures(key, filter);
    const res = await Promise.allSettled(list.map((f) => f.retry()));
    return res.every((r) => r.status === "fulfilled");
  }

  /** Для useSyncExternalStore. */
  subscribe = (cb: () => void): (() => void) => { this.subs.add(cb); return () => { this.subs.delete(cb); }; };
  version = (): number => this.ver;

  /** Есть ли где-нибудь несохранённое, от чего зависит число (запросы, параметры). */
  anyBlocking(): boolean { for (const m of this.fails.values()) for (const f of m.values()) if (isBlocking(f.part)) return true; return false; }
}

/** Части, от которых зависит число: запросы шагов, параметры, плитки и параметры дашборда. Название расчёт не блокирует. */
export const isBlocking = (part: string): boolean => part === "params" || part.startsWith("step:") || part.startsWith("tile:") || part === "dash";

export const saves = new SaveQueue();
export const analysisKey = (project: string, analysis: string): string => `a:${project}:${analysis}`;
export const dashboardKey = (project: string, dashboard: string): string => `d:${project}:${dashboard}`;

/** Одинаковые запросы, идущие одновременно, получают один ответ. */
const inflight = new Map<string, Promise<unknown>>();
export function dedupe<T>(key: string, make: () => Promise<T>): Promise<T> {
  const have = inflight.get(key);
  if (have) return have as Promise<T>;
  const p = make().finally(() => { inflight.delete(key); });
  inflight.set(key, p);
  return p;
}

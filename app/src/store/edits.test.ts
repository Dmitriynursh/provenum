import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Analysis, Param } from "../api/types";

// Служба подставлена: на каждое сохранение отвечает с задержкой, обратной порядку (первое самое медленное).
let received: Param[][] = [];
let delays: number[] = [];
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));
vi.mock("../api/client", () => {
  class CoreError extends Error { constructor(public rpc: { code: string; message: string }) { super(rpc.message); } }
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {},
    toRpcError: (e: unknown) => (e instanceof CoreError ? e.rpc : (e as { code: string; message: string })),
    call: async (method: string, p: { params?: Param[] }) => {
      if (method === "analysis.update") { received.push(p.params!); await delay(delays.shift() ?? 0); return { id: "a", params: p.params, steps: [] } as unknown as Analysis; }
      if (method === "project.get") return { path: "P", analyses: [], dashboards: [], sources: [] };
      throw new Error("unexpected " + method);
    },
  };
});

const period = (start: string, end: string): Param[] => [{ name: "period", type: "date_range", value: { start, end } }];

describe("правки параметров поверх последнего введённого", () => {
  beforeEach(() => { received = []; });

  it("три быстрые правки с медленными ответами: на службе и на экране последнее по каждому полю", async () => {
    const { drafts } = await import("../lib/draft");
    const { editParams, paramsKey } = await import("./edits");
    const { getState } = await import("./store");
    const stored = period("2024-01-01", "2024-12-31");
    delays = [60, 30, 1]; // ответы приходят в обратном порядке
    const setEnd = (end: string) => (cur: Param[]) => cur.map((p) => ({ ...p, value: { ...(p.value as { start: string; end: string }), end } }));
    const setStart = (start: string) => (cur: Param[]) => cur.map((p) => ({ ...p, value: { ...(p.value as { start: string; end: string }), start } }));
    // каждая правка берёт «сохранённое» из одного и того же старого состояния, как при отрисовке до обновления
    const a = editParams("P", "a", stored, setEnd("2030-01-01"));
    const b = editParams("P", "a", stored, setStart("2025-01-01"));
    const c = editParams("P", "a", stored, setEnd("2025-07-01"));
    // на экране сразу последнее по каждому полю
    expect(drafts.get(paramsKey("P", "a"), stored)).toEqual(period("2025-01-01", "2025-07-01"));
    expect(await Promise.all([a.done, b.done, c.done])).toEqual([true, true, true]);
    // на службе ушли по порядку, у каждого значения собраны из предыдущего
    expect(received).toEqual([period("2024-01-01", "2030-01-01"), period("2025-01-01", "2030-01-01"), period("2025-01-01", "2025-07-01")]);
    // ответы на старые правки в окно не попали, после последнего черновик снят
    expect(getState().analyses["a"]?.params).toEqual(period("2025-01-01", "2025-07-01"));
    expect(drafts.has(paramsKey("P", "a"))).toBe(false);
  });

  it("конец раньше начала по пути не отправляется и не ошибка; верное значение уходит", async () => {
    const { drafts } = await import("../lib/draft");
    const { editParams, paramsKey, periodInvalid } = await import("./edits");
    const stored = period("2024-01-01", "2024-12-31");
    delays = [];
    const r1 = editParams("P", "b", stored, (cur) => cur.map((p) => ({ ...p, value: { start: "2025-03-01", end: (p.value as { end: string }).end } })));
    expect(periodInvalid(r1.next)).not.toBeNull();
    expect(received).toHaveLength(0);
    expect(await r1.done).toBe(true);
    expect(drafts.has(paramsKey("P", "b"))).toBe(true); // человек видит, что ввёл
    const r2 = editParams("P", "b", stored, (cur) => cur.map((p) => ({ ...p, value: { ...(p.value as { start: string; end: string }), end: "2025-06-01" } })));
    await r2.done;
    expect(received).toEqual([period("2025-03-01", "2025-06-01")]);
  });
});

describe("период без даты «данные по»", () => {
  it("пустой период не отправляется, запуск ждёт «Укажите период»", async () => {
    const { periodProblem } = await import("./edits");
    expect(periodProblem(period("", ""))?.kind).toBe("missing");
    expect(periodProblem(period("2025-01-01", ""))?.kind).toBe("missing");
    expect(periodProblem(period("2025-03-01", "2025-03-01"))?.kind).toBe("order"); // служба требует конец позже начала
    expect(periodProblem(period("2025-03-01", "2025-04-01"))).toBeNull();
    expect(periodProblem(period("2025-03-15", "2025-03-16"))).toBeNull(); // один день: начало равно последнему дню
    expect(periodProblem(period("2025-12-01", "2026-01-01"))).toBeNull(); // «с 01.12 по 31.12»
  });
});

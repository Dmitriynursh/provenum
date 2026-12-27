import { describe, expect, it } from "vitest";
import { SaveQueue, dedupe, isBlocking } from "./queue";

const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

describe("очередь сохранений", () => {
  it("ответы приходят в обратном порядке, а на службе сохранено последнее", async () => {
    const q = new SaveQueue();
    const stored: string[] = [];
    // служба «отвечает» первому медленно, второму быстро, но задания идут по одному
    const save = (v: string, ms: number) => q.run("a", "params", async () => { await delay(ms); stored.push(v); return v; });
    const a = save("начало", 30), b = save("конец", 1);
    await Promise.all([a, b]);
    expect(stored).toEqual(["начало", "конец"]);
  });

  it("за старым заданием есть новое: pending > 1, ответ на старое в окне не показываем", async () => {
    const q = new SaveQueue();
    const shown: string[] = [];
    const save = (v: string) => q.run("a", "params", async () => { await delay(5); if (q.pending("a") <= 1) shown.push(v); return v; });
    await Promise.all([save("1"), save("2"), save("3")]);
    expect(shown).toEqual(["3"]);
  });

  it("idle ждёт конца очереди; отказ запоминается по части и снимается успехом той же части", async () => {
    const q = new SaveQueue();
    const p1 = q.run("a", "params", async () => { await delay(10); throw new Error("нет"); }).catch(() => "упало");
    await q.idle("a");
    expect(q.failures("a").map((f) => f.part)).toEqual(["params"]);
    await p1;
    await q.run("a", "params", async () => 1);
    expect(q.failures("a")).toHaveLength(0);
    expect(q.pending("a")).toBe(0);
  });

  it("А не сохранился, Б сохранился: признак А остаётся, расчёт блокируется; повтор А снимает", async () => {
    const q = new SaveQueue();
    let ok = false;
    await q.run("a", "step:A", async () => { if (!ok) throw new Error("служба недоступна"); }, "запрос «А»").catch(() => {});
    await q.run("a", "step:B", async () => {}, "запрос «Б»");
    await q.run("a", "title", async () => {});
    const blocking = () => q.failures("a", isBlocking);
    expect(blocking().map((f) => f.label)).toEqual(["запрос «А»"]);
    ok = true;
    expect(await q.retry("a", isBlocking)).toBe(true);
    expect(blocking()).toHaveLength(0);
  });

  it("неудача с названием расчёт не блокирует", async () => {
    const q = new SaveQueue();
    await q.run("a", "title", async () => { throw new Error("x"); }).catch(() => {});
    expect(q.failures("a")).toHaveLength(1);
    expect(q.failures("a", isBlocking)).toHaveLength(0);
    expect(q.anyBlocking()).toBe(false);
  });

  it("откат параметра к сохранённому значению снимает признак", async () => {
    const q = new SaveQueue();
    await q.run("a", "params", async () => { throw new Error("x"); }).catch(() => {});
    expect(q.anyBlocking()).toBe(true);
    q.clear("a", "params");
    expect(q.anyBlocking()).toBe(false);
  });

  it("разные ключи не ждут друг друга", async () => {
    const q = new SaveQueue();
    const order: string[] = [];
    await Promise.all([q.run("x", "p", async () => { await delay(20); order.push("x"); }), q.run("y", "p", async () => { order.push("y"); })]);
    expect(order).toEqual(["y", "x"]);
  });
});

describe("одинаковые запросы", () => {
  it("идущие одновременно получают один ответ, после завершения запрос идёт заново", async () => {
    let calls = 0;
    const make = async () => { calls++; await delay(5); return calls; };
    const [a, b] = await Promise.all([dedupe("k", make), dedupe("k", make)]);
    expect(a).toBe(b);
    expect(calls).toBe(1);
    await dedupe("k", make);
    expect(calls).toBe(2);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { saves } from "../lib/queue";
import { prepareClose } from "./actions";

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

describe("закрытие программы", () => {
  beforeEach(() => { vi.stubGlobal("HTMLElement", class {}); vi.stubGlobal("document", { activeElement: null }); });
  afterEach(() => { saves.clearAll("k"); vi.unstubAllGlobals(); });

  it("ждёт сохранение, которое ещё идёт", async () => {
    let done = false;
    void saves.run("k", "step:1", async () => { await wait(60); done = true; });
    expect(await prepareClose(1000)).toEqual([]);
    expect(done).toBe(true);
  });

  it("снимает фокус с поля: текст запроса уходит на сохранение и попадает в службу до закрытия", async () => {
    class El { blur() { void saves.run("k", "step:1", async () => { await wait(30); sent.push("select 2"); }); } }
    const sent: string[] = [];
    vi.stubGlobal("HTMLElement", El);
    vi.stubGlobal("document", { activeElement: new El() });
    expect(await prepareClose(1000)).toEqual([]);
    expect(sent).toEqual(["select 2"]);
  });

  it("называет несохранённое и не разрешает закрыть", async () => {
    await saves.run("k", "step:1", async () => { throw new Error("диск"); }, "запрос «Выручка»").catch(() => {});
    expect(await prepareClose(1000)).toEqual(["запрос «Выручка»"]);
  });

  it("сохранение зависло: не ждёт вечно и говорит об этом", async () => {
    let free = () => {};
    void saves.run("k", "step:1", () => new Promise<void>((r) => { free = r; }));
    expect(await prepareClose(40)).toHaveLength(1);
    free();
  });

  it("правка, открытая только в поле (заметка, переименование), и неотправляемый период называются при закрытии", async () => {
    const { drafts } = await import("../lib/draft");
    const { paramsKey } = await import("./edits");
    drafts.edit(paramsKey("P", "a"), [], () => [{ name: "period", type: "date_range", value: { start: "2025-03-01", end: "2025-03-01" } }]); // последний день раньше начала
    const left = await prepareClose(500);
    expect(left.length).toBe(1);
    drafts.clear(paramsKey("P", "a"));
    expect(await prepareClose(500)).toEqual([]);
  });
});

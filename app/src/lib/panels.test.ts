// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const load = async () => { vi.resetModules(); return import("./panels"); };

describe("панели", () => {
  beforeEach(() => { localStorage.clear(); });
  afterEach(() => { vi.restoreAllMocks(); });

  it("середина не уже 460: ширина упирается в свободное место", async () => {
    const p = await load();
    // окно 1100, слева 212: правой остаётся 1100 - 460 - 212 = 428
    expect(p.fit("R", 700, 1100, 212)).toEqual({ hide: false, width: 428 });
    expect(p.fit("R", 300, 1100, 212)).toEqual({ hide: false, width: 300 });
    // нужно больше места, чем есть, но не ниже нижнего предела: панель не уже 280
    expect(p.fit("R", 400, 800, 212)).toEqual({ hide: false, width: 280 });
  });

  it("дотянуть до упора прячет панель, чуть меньше обычного — нет", async () => {
    const p = await load();
    expect(p.fit("R", 280 - 71, 1536, 212).hide).toBe(true);
    expect(p.fit("R", 280 - 69, 1536, 212).hide).toBe(false);
    expect(p.fit("L", 168 - 71, 1536, 0).hide).toBe(true);
    expect(p.fit("L", 500, 1536, 340)).toEqual({ hide: false, width: 380 }); // верхний предел левой
  });

  it("ширина и скрытость запоминаются и читаются заново", async () => {
    const p = await load();
    p.resize("R", "talk", 450, 1536, true);
    p.resize("L", "talk", 260, 1536, true);
    p.hide("R");
    const q = await load(); // как после перезапуска окна
    expect(q.rWidth("talk")).toBe(450);
    expect(q.lWidth()).toBe(260);
    expect(q.getPanels().hR).toBe(true);
    expect(q.getPanels().hL).toBe(false);
  });

  it("двойной щелчок возвращает обычную ширину и показывает панель", async () => {
    const p = await load();
    p.resize("R", "passport", 500, 1536, true);
    p.hide("R");
    p.resetWidth("R", "passport");
    expect(p.rWidth("passport")).toBe(372);
    expect(p.getPanels().hR).toBe(false);
    p.resetWidth("L", "talk");
    expect(p.lWidth()).toBe(212);
  });

  it("у каждого вида правой панели своя ширина", async () => {
    const p = await load();
    p.resize("R", "src", 400, 1536, true);
    expect(p.rWidth("src")).toBe(400);
    expect(p.rWidth("talk")).toBe(340);
  });

  it("если хранилище закрыто, работаем без него", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("закрыто"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("закрыто"); });
    const p = await load();
    expect(p.lWidth()).toBe(212);
    p.toggle("L");
    expect(p.getPanels().hL).toBe(true);
    p.resize("R", "talk", 420, 1536, true);
    expect(p.rWidth("talk")).toBe(420);
  });

  it("испорченное хранилище не ломает запуск", async () => {
    localStorage.setItem("provenum.panels.v2", "{не json");
    const p = await load();
    expect(p.lWidth()).toBe(212);
    localStorage.setItem("provenum.panels.v2", JSON.stringify({ L: 9999, R: { talk: 1 } }));
    const q = await load();
    expect(q.lWidth()).toBe(380);
    expect(q.rWidth("talk")).toBe(280);
  });

  it("окно стало уже: панели втискиваются обратно", async () => {
    const p = await load();
    p.resize("R", "talk", 600, 1536, true);
    p.refit(1024, "talk", true);
    expect(p.rWidth("talk")).toBeLessThanOrEqual(1024 - 460 - p.lWidth());
  });
});

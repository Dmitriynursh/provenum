import { describe, expect, it } from "vitest";
import { clampBox, nextFreeY, resolve } from "./grid";

describe("сетка дашборда", () => {
  it("границы", () => {
    expect(clampBox({ x: 10, y: -3, w: 6, h: 1 })).toEqual({ x: 6, y: 0, w: 6, h: 2 });
    expect(clampBox({ x: 0, y: 0, w: 99, h: 3 }).w).toBe(12);
  });
  it("плитки не налезают друг на друга", () => {
    const out = resolve([{ id: "a", x: 0, y: 0, w: 6, h: 4 }, { id: "b", x: 6, y: 0, w: 6, h: 4 }, { id: "c", x: 0, y: 4, w: 12, h: 2 }], "b");
    const a = out.find((t) => t.id === "a")!;
    expect(a.y).toBe(0);
    const moved = resolve([{ id: "a", x: 0, y: 0, w: 6, h: 4 }, { id: "b", x: 0, y: 0, w: 6, h: 4 }], "b");
    expect(moved.find((t) => t.id === "b")!.y).toBe(0);
    expect(moved.find((t) => t.id === "a")!.y).toBe(4);
  });
  it("свободная строка", () => { expect(nextFreeY([{ x: 0, y: 0, w: 2, h: 3 }, { x: 0, y: 3, w: 2, h: 4 }])).toBe(7); });
});

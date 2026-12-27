import { describe, expect, it } from "vitest";
import { firstFree, toSave } from "./tiles";

describe("место новой плитки", () => {
  it("пустой дашборд: левый верхний угол", () => expect(firstFree([], 6, 3)).toEqual({ x: 0, y: 0 }));
  it("левая половина занята: плитка встаёт справа, а не ниже", () => expect(firstFree([{ x: 0, y: 0, w: 6, h: 3 }], 6, 3)).toEqual({ x: 6, y: 0 }));
  it("обе половины заняты: ниже; дыра между плитками тоже годится", () => {
    expect(firstFree([{ x: 0, y: 0, w: 6, h: 3 }, { x: 6, y: 0, w: 6, h: 3 }], 6, 3)).toEqual({ x: 0, y: 3 });
    expect(firstFree([{ x: 0, y: 0, w: 12, h: 1 }, { x: 0, y: 1, w: 4, h: 3 }, { x: 8, y: 1, w: 4, h: 3 }], 4, 3)).toEqual({ x: 4, y: 1 });
  });
  it("широкая плитка не лезет в узкую дыру", () => expect(firstFree([{ x: 0, y: 0, w: 6, h: 2 }, { x: 8, y: 0, w: 4, h: 2 }], 6, 2)).toEqual({ x: 0, y: 2 }));
  it("сохранение не теряет текст, свой вид и сравнение", () => {
    const s = toSave({ id: "a", kind: "text", text: "т", view: { type: "bar", y: [] }, compare: { with: "year" }, stepId: "", analysisId: "", title: "x", at: { x: 0, y: 0, w: 1, h: 1 }, params: {}, ignores: [] } as never);
    expect(s).toMatchObject({ kind: "text", text: "т", view: { type: "bar" }, compare: { with: "year" } });
  });
});

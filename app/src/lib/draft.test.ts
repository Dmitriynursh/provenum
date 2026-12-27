import { describe, expect, it } from "vitest";
import { Drafts } from "./draft";

describe("черновики", () => {
  it("правка строится поверх последнего введённого, а не поверх прочитанного", () => {
    const d = new Drafts();
    const stored = { x: 0, y: 0 };
    d.edit("k", stored, (c) => ({ ...c, x: c.x + 1 }));
    const next = d.edit("k", stored, (c) => ({ ...c, x: c.x + 1 })); // обе правки видят одно и то же старое «прочитанное»
    expect(next).toEqual({ x: 2, y: 0 });
    expect(d.get("k", stored)).toEqual({ x: 2, y: 0 });
  });
  it("clearIf снимает черновик, только если он тот, что ушёл на сохранение", () => {
    const d = new Drafts();
    const sent = d.edit("k", 1, (c) => c + 1);
    const newer = d.edit("k", 1, (c) => c + 10);
    d.clearIf("k", sent);
    expect(d.has("k")).toBe(true);
    d.clearIf("k", newer);
    expect(d.has("k")).toBe(false);
  });
});

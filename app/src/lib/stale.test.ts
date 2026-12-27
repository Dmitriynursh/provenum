import { describe, expect, it } from "vitest";
import type { Project } from "../api/types";
import { hasStale } from "./stale";

const proj = (analyses: boolean[], dashboards: boolean[]) => ({ analyses: analyses.map((stale) => ({ stale })), dashboards: dashboards.map((stale) => ({ stale })) }) as unknown as Project;

describe("карточка «Пересчитать» по проекту", () => {
  it("устарел только дашборд: карточка есть", () => expect(hasStale(proj([false], [false, true]))).toBe(true));
  it("устарел только анализ: карточка есть", () => expect(hasStale(proj([true], [false]))).toBe(true));
  it("ничего не устарело или проекта нет: карточки нет", () => { expect(hasStale(proj([false], [false]))).toBe(false); expect(hasStale(null)).toBe(false); });
});

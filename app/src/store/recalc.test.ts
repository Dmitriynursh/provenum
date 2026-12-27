import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CoreEvent, Project } from "../api/types";

// Окно с подставленным клиентом: служба отвечает по сценарию, события заданий приходим мы сами.
let handler: (e: CoreEvent) => void = () => {};
let jobFails: Set<string> = new Set();
let calls: string[] = [];
let project: Project;

vi.mock("../api/client", () => {
  class CoreError extends Error { constructor(public rpc: { code: string; message: string }) { super(rpc.message); } }
  return {
    CoreError,
    initClient: async () => ({ name: "test" }),
    onEvent: (cb: (e: CoreEvent) => void) => { handler = cb; return () => {}; },
    restartCore: async () => {},
    toRpcError: (e: unknown) => (e instanceof CoreError ? e.rpc : (e as { code: string; message: string })),
    call: async (method: string, p: { analysis?: string; dashboard?: string }) => {
      calls.push(method + (p.analysis ?? p.dashboard ?? ""));
      if (method === "app.info") return { settings: { language: "ru", theme: "light" }, projects: [] };
      if (method === "project.get") return project;
      if (method === "step.run" || method === "dashboard.refresh") {
        const job = `j-${calls.length}`;
        queueMicrotask(() => handler({ type: "job.done", job, ...(jobFails.has(p.analysis ?? p.dashboard ?? "") ? { error: { code: "bad_sql", message: "В запросе ошибка" } } : {}) } as CoreEvent));
        return { job };
      }
      throw new Error("unexpected " + method);
    },
  };
});

const card = (over: object) => ({ id: "x", title: "t", state: "clean", stale: false, updatedAt: "", refreshedAt: null, ...over });
const base = (): Project => ({ path: "P", name: "n", timezone: "UTC", trusted: true, demo: false, sources: [], analyses: [], dashboards: [], questions: 0, canUndo: false, canRedo: false, notice: null } as unknown as Project);

describe("пересчёт устаревшего", () => {
  beforeEach(async () => {
    calls = []; jobFails = new Set();
    project = base();
    const { boot } = await import("./actions");
    await boot();
  });

  it("неудачный расчёт не даёт «готово»: возвращает false и показывает ошибку", async () => {
    const { recalcAffected } = await import("./actions");
    const { set, getState } = await import("./store");
    project = { ...base(), analyses: [card({ id: "a1", stale: true }), card({ id: "a2", stale: true })] } as unknown as Project;
    set({ project, toasts: [] });
    jobFails.add("a1");
    const ok = await recalcAffected();
    expect(ok).toBe(false);
    expect(getState().toasts.some((x) => x.kind === "error" && x.text.includes("В запросе ошибка"))).toBe(true);
    expect(calls.filter((c) => c === "step.runa2")).toHaveLength(1); // второй анализ всё равно пересчитан
  });

  it("успешный пересчёт возвращает true и не показывает ошибок", async () => {
    const { recalcAffected } = await import("./actions");
    const { set, getState } = await import("./store");
    project = { ...base(), analyses: [card({ id: "a1", stale: true })] } as unknown as Project;
    set({ project, toasts: [] });
    expect(await recalcAffected()).toBe(true);
    expect(getState().toasts.filter((x) => x.kind === "error")).toHaveLength(0);
  });

  it("обновляются только устаревшие дашборды; устарел один дашборд, анализы не запускаются", async () => {
    const { recalcAffected } = await import("./actions");
    const { set } = await import("./store");
    project = { ...base(), analyses: [card({ id: "a1", stale: false })], dashboards: [card({ id: "d1", stale: true }), card({ id: "d2", stale: false })] } as unknown as Project;
    set({ project, toasts: [] });
    await recalcAffected();
    expect(calls.filter((c) => c.startsWith("step.run"))).toHaveLength(0);
    expect(calls.filter((c) => c.startsWith("dashboard.refresh"))).toEqual(["dashboard.refreshd1"]);
  });
});

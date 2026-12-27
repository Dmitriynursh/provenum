// @vitest-environment jsdom
// Настройка графика шага не пропадает, если программу закрывают раньше, чем сработала задержка автосохранения.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { Analysis } from "../api/types";
import { FakeCore } from "../api/fake";
import { seedEditor } from "../api/fake/editor";
import { canCloseWindow, prepareClose } from "../store/actions";
import { set } from "../store/store";

vi.mock("echarts/core", async (orig) => { const m = await orig<typeof import("echarts/core")>(); return { ...m, init: () => ({ setOption() {}, on() {}, off() {}, resize() {}, dispose() {} }) }; });
let core: FakeCore;
const calls: string[] = [];
vi.mock("../api/client", () => ({ CoreError: class extends Error {}, initClient: async () => ({}), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never, pickFiles: async () => [], pickSave: async () => null,
  call: async (m: string, p: unknown) => { calls.push(m); return structuredClone(await core.handle(m as never, p as never)); } }));

beforeAll(() => { globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never; globalThis.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as never; });
beforeEach(async () => {
  core = new FakeCore(() => {}); core.settings.language = "ru";
  const path = [...core.projects.keys()][0]!; seedEditor(core.projects.get(path)!);
  calls.length = 0;
  set({ project: structuredClone(await core.handle("project.open" as never, { path } as never)) as never, toasts: [], info: { settings: { language: "ru", theme: "light" }, model: {} } as never });
});
afterEach(() => cleanup());

describe("панель настройки шага и закрытие программы", () => {
  it("правка в 300 мс до автосохранения: закрывать нельзя, prepareClose отправляет её и ждёт", async () => {
    const path = [...core.projects.keys()][0]!;
    const a = (await core.handle("analysis.get" as never, { project: path, analysis: "ed" } as never)) as Analysis;
    const step = structuredClone(a.steps.find((s) => s.id === "ed-month")!);
    const { StepChartPanel } = await import("./Step");
    render(<StepChartPanel step={step} result={step.result!} analysis="ed" project={path} onClose={() => {}} />);
    expect(canCloseWindow()).toBe(true);
    fireEvent.change(screen.getByLabelText("Подписи значений"), { target: { value: "all" } });
    expect(calls.filter((c) => c === "step.save")).toHaveLength(0); // задержка ещё идёт
    expect(canCloseWindow()).toBe(false); // закрытие спросит или дождётся, правка не потеряется
    const lost = await prepareClose(3000);
    expect(lost).toEqual([]);
    expect(calls.filter((c) => c === "step.save")).toHaveLength(1);
    const saved = (await core.handle("analysis.get" as never, { project: path, analysis: "ed" } as never)) as Analysis;
    expect(saved.steps.find((s) => s.id === "ed-month")!.chart!.look!.labels).toBe("all");
    await waitFor(() => expect(canCloseWindow()).toBe(true));
  });
  it("уход с панели (закрыть её крестиком) тоже досохраняет правку", async () => {
    const path = [...core.projects.keys()][0]!;
    const a = (await core.handle("analysis.get" as never, { project: path, analysis: "ed" } as never)) as Analysis;
    const step = structuredClone(a.steps.find((s) => s.id === "ed-month")!);
    const { StepChartPanel } = await import("./Step");
    const { unmount } = render(<StepChartPanel step={step} result={step.result!} analysis="ed" project={path} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("Легенда"), { target: { value: "none" } });
    unmount();
    await waitFor(() => expect(calls.filter((c) => c === "step.save")).toHaveLength(1));
  });
});

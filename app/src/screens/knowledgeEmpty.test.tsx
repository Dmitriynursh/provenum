// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getState, set } from "../store/store";

vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never,
    call: async (method: string) => (method === "knowledge.list" ? { facts: [], questions: [] } : method === "source.tables" ? [] : {}),
  };
});

beforeEach(() => { set({ project: { path: "P", name: "n", timezone: "UTC", questions: 0, analyses: [], dashboards: [], sources: [] } as never, route: { name: "knowledge" } }); });
afterEach(() => cleanup());

describe("«Знания»: пусто до первого изучения", () => {
  it("объясняет, откуда возьмутся знания, и даёт открыть «Источники» или добавить своё", async () => {
    const { Knowledge } = await import("./Knowledge");
    render(<Knowledge />);
    expect(await screen.findByText("Знаний пока нет")).toBeTruthy();
    expect(screen.getByText(/после первого анализа по таблице или когда вы изучите её в «Источниках»/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /Добавить знание/ }).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Открыть «Источники»" }));
    expect(getState().route.name).toBe("sources");
  });
  it("в тексте нет обещания изучить данные при подключении", async () => {
    const { ru } = await import("../i18n/ru");
    const { en } = await import("../i18n/en");
    const all = JSON.stringify(ru) + JSON.stringify(en);
    for (const bad of ["Знакомлюсь с данными", "Подключить и изучить", "Getting to know the data", "Connect and study", "запустите изучение"]) expect(all).not.toContain(bad);
  });
});

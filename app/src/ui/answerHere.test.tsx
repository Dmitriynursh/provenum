// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Analysis, Finding, HumanQuestion, Turn } from "../api/types";
import { set } from "../store/store";

let questions: HumanQuestion[] = [];
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never,
    call: async (method: string) => (method === "knowledge.list" ? { facts: [], questions } : {}),
  };
});

const q = (over: Partial<HumanQuestion>): HumanQuestion => ({ id: "q-date", text: "Какая дата главная?", basis: "", affects: "", options: [{ id: "0", label: "По дате заказа" }], answer: null, previous: null, ...over });
const finding = (question?: string): Finding => ({ id: "date", result: "warning", title: "Дата периода", message: "", fix: "", ...(question ? { question } : {}) } as Finding);

beforeEach(async () => {
  set({ project: { path: "P", name: "n", timezone: "UTC", questions: 1, analyses: [], dashboards: [], sources: [] } as never });
  (await import("./AnswerHere")).invalidateQuestions();
});
afterEach(() => cleanup());

describe("«Ответить» рядом с оговоркой", () => {
  it("вопрос открыт: кнопка есть и открывает карточку вопроса здесь же", async () => {
    questions = [q({})];
    const { AnswerHere } = await import("./AnswerHere");
    render(<AnswerHere id="q-date" />);
    const btn = await screen.findByRole("button", { name: "Ответить" });
    btn.click();
    expect(await screen.findByText("Какая дата главная?")).toBeTruthy();
  });
  it("вопрос уже отвечен, исчез или номера нет: кнопки нет", async () => {
    const { AnswerHere, invalidateQuestions } = await import("./AnswerHere");
    questions = [q({ answer: { option: "0", label: "По дате заказа", at: "2026-12-26T10:00:00+05:00", changed: [] } })];
    const a = render(<AnswerHere id="q-date" />);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Ответить" })).toBeNull());
    a.unmount(); questions = []; invalidateQuestions();
    const b = render(<AnswerHere id="q-date" />);
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("button", { name: "Ответить" })).toBeNull();
    b.unmount();
    render(<AnswerHere id={null} />);
    expect(screen.queryByRole("button", { name: "Ответить" })).toBeNull();
  });
  it("номер вопроса берётся из находки, без него null", async () => {
    const { findingQuestion } = await import("./AnswerHere");
    expect(findingQuestion(finding("q-date"))).toBe("q-date");
    expect(findingQuestion(finding())).toBeNull();
  });
  it("один вопрос у оговорок нескольких шагов: сгруппирован, у одного шага нет", async () => {
    const { groupedQuestions } = await import("../screens/Step");
    const step = (q?: string) => ({ findings: [finding(q)] });
    expect([...groupedQuestions({ steps: [step("q-date"), step("q-date"), step("q-unit")] } as unknown as Analysis)]).toEqual(["q-date"]);
    expect(groupedQuestions({ steps: [step("q-date"), step()] } as unknown as Analysis).size).toBe(0);
  });
});

describe("причины остановки ответа модели", () => {
  const turn = (status: Turn["status"], reasonCode?: string): Turn => ({ id: "t", status, reason: "слова службы", reasonCode } as unknown as Turn);
  const names = () => screen.getAllByRole("button").map((b) => b.textContent);
  it.each([
    ["error", "model_auth", ["Открыть настройки модели"]],
    ["error", "model_connection", ["Повторить", "Открыть настройки модели"]],
    ["error", "model_protocol", ["Повторить", "Открыть настройки модели"]],
    ["limit", "turn_limit", ["Изменить предел", "Продолжить"]],
    ["limit", "month_limit", ["Изменить предел"]],
  ] as const)("%s %s: слова службы и нужные действия", async (status, code, buttons) => {
    const { TurnStop } = await import("../screens/Chat");
    render(<TurnStop turn={turn(status, code)} cont={() => {}} />);
    expect(screen.getByText("слова службы")).toBeTruthy();
    expect(names()).toEqual(buttons);
  });
});

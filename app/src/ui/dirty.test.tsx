// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Fact, Step } from "../api/types";
import { dirtyLabels } from "../lib/dirty";
import { go, openProject, prepareClose } from "../store/actions";
import { getState, set } from "../store/store";

// Служба подставлена: сохранения проходят, ответы нужны только чтобы форма закрылась
vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return {
    CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {},
    toRpcError: (e: unknown) => e as never,
    call: async (method: string) => (method === "app.info" ? { settings: { language: "ru", theme: "light" }, projects: [], model: modelStatus } : method === "model.save" ? modelStatus : {}),
  };
});

const modelStatus = { missing: [] as string[], configured: true, provider: "anthropic", model: "claude", baseUrl: null, hasKey: false, tested: true, turnLimit: "0.50", monthLimit: "20.00", monthSpent: "1.00", price: null };

beforeEach(() => {
  vi.stubGlobal("HTMLElement", HTMLElement);
  set({ info: { settings: { language: "ru", theme: "light" }, projects: [], model: modelStatus } as never, project: null, route: { name: "settings" } });
});
afterEach(() => { cleanup(); });

const labels = async () => { const l = await prepareClose(300); return l; };

describe("открытая правка называется при закрытии, пока она не сохранена и не отменена", () => {
  it("текст заметки: изменили, закрытие называет; сохранили или отменили, не называет", async () => {
    const { NoteEditor } = await import("../screens/Step");
    const step = { id: "s1", title: "Вывод по выручке", text: "старый текст" } as unknown as Step;
    const onSave = vi.fn(), onCancel = vi.fn();
    const view = render(<NoteEditor step={step} onSave={onSave} onCancel={onCancel} />);
    expect(dirtyLabels()).toEqual([]); // открыли, не меняли
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "новый текст" } });
    expect(await labels()).toEqual(["текст заметки «Вывод по выручке»"]);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "старый текст" } }); // вернули как было
    expect(await labels()).toEqual([]);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "ещё текст" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(onSave).toHaveBeenCalledWith("ещё текст");
    view.unmount(); // после сохранения редактор закрывается
    expect(await labels()).toEqual([]);
    const again = render(<NoteEditor step={step} onSave={onSave} onCancel={onCancel} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "отменим" } });
    expect(await labels()).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    again.unmount();
    expect(await labels()).toEqual([]);
  });

  it("новое знание: пока не сохранено, закрытие называет; без текста сохранить нельзя", async () => {
    const { NoteForm } = await import("../screens/Knowledge");
    set({ project: { path: "P", sources: [] } as never });
    const onDone = vi.fn();
    const view = render(<NoteForm onDone={onDone} onCancel={() => {}} />);
    const save = screen.getByRole("button", { name: "Сохранить" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(await labels()).toEqual([]);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Отменённые не считаем" } });
    expect(await labels()).toEqual(["новое знание"]);
    fireEvent.click(save);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    view.unmount();
    expect(await labels()).toEqual([]);
  });

  it("правка факта в «Знаниях»", async () => {
    const { FactRow } = await import("../screens/Knowledge");
    const fact = { id: "f1", source: "s", table: "t", kind: "rule", text: "Выручка без возвратов", status: "assumed", basis: "по данным", affectsNumbers: false } as Fact;
    render(<FactRow f={fact} project="P" onChange={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить" }));
    expect(await labels()).toEqual([]);
    const field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "Выручка с возвратами" } });
    expect(await labels()).toEqual(["правка знания"]);
    fireEvent.keyDown(field, { key: "Escape" }); // отмена
    await waitFor(() => expect(dirtyLabels()).toEqual([]));
    fireEvent.click(screen.getByRole("button", { name: "Исправить" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "ещё правка" } });
    expect(dirtyLabels()).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" })); // сохранение: форма закрывается
    await waitFor(() => expect(dirtyLabels()).toEqual([]));
  });

  it("ключ модели: названо «настройки модели», сам ключ нигде не виден; после сохранения не называется", async () => {
    const { SettingsScreen } = await import("../screens/Settings");
    render(<SettingsScreen />);
    expect(dirtyLabels()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: /^Anthropic/ }));
    const secret = "sk-ant-ОЧЕНЬ-СЕКРЕТНО-12345";
    fireEvent.change(document.getElementById("m-key")!, { target: { value: secret } });
    const left = await labels();
    expect(left).toEqual(["настройки модели"]);
    expect(JSON.stringify([...left, ...dirtyLabels()])).not.toContain(secret);
    fireEvent.change(document.getElementById("m-name")!, { target: { value: "claude" } });
    fireEvent.submit(document.getElementById("m-key")!.closest("form")!);
    await waitFor(() => expect(document.getElementById("m-key")).toBeNull()); // сохранено: форма закрылась
    await waitFor(() => expect(dirtyLabels()).toEqual([]));
  });

  it("уход на другой экран и смена проекта с открытой правкой заметки спрашивают, а не теряют молча", async () => {
    const { NoteEditor } = await import("../screens/Step");
    const step = { id: "s1", title: "Вывод", text: "было" } as unknown as Step;
    set({ route: { name: "analysis", id: "a1" } });
    render(<NoteEditor step={step} onSave={() => {}} onCancel={() => {}} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "набрано, не сохранено" } });
    go({ name: "sources" });
    expect(getState().route).toEqual({ name: "analysis", id: "a1" }); // остались
    expect(getState().leaveAsk?.what).toEqual(["текст заметки «Вывод»"]);
    set({ leaveAsk: null });
    expect(await openProject("C:\\P")).toBe(false); // смена проекта тоже спрашивает
    expect(getState().leaveAsk).not.toBeNull();
    set({ leaveAsk: null });
    // тот же анализ (другой шаг в адресе): не спрашиваем
    go({ name: "analysis", id: "a1", step: "s2" });
    expect(getState().leaveAsk).toBeNull();
  });
});

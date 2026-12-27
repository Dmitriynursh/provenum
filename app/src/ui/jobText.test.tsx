// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { set } from "../store/store";
import { JobText } from "./JobText";

afterEach(() => { cleanup(); set({ jobs: {} }); });

describe("ход задания виден человеку", () => {
  it("«Первый раз читаю таблицу …» показывается там, где идёт запуск", () => {
    set({ jobs: { j1: { id: "j1", done: 0, total: null, text: "Первый раз читаю таблицу sales.orders…", finished: false } } });
    render(<JobText job="j1" />);
    expect(screen.getByText("Первый раз читаю таблицу sales.orders…")).toBeTruthy();
  });
  it("задание закончилось или чужое: строки нет; без номера берётся последнее идущее", () => {
    set({ jobs: { j1: { id: "j1", done: 1, total: 1, text: "старое", finished: true }, j2: { id: "j2", done: 0, total: null, text: "идёт другое", finished: false } } });
    const a = render(<JobText job="j1" />);
    expect(screen.queryByText("старое")).toBeNull();
    a.unmount();
    render(<JobText />);
    expect(screen.getByText("идёт другое")).toBeTruthy();
    act(() => set({ jobs: {} }));
    expect(screen.queryByText("идёт другое")).toBeNull();
  });
});

// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { set } from "../store/store";

vi.mock("../api/client", () => {
  class CoreError extends Error {}
  return { CoreError, initClient: async () => ({ name: "test" }), onEvent: () => () => {}, restartCore: async () => {}, toRpcError: (e: unknown) => e as never, call: async () => ({}) };
});

function Bomb({ boom, text = "ничего" }: { boom: boolean; text?: string }) {
  if (boom) throw new TypeError("Cannot read properties of undefined (reading 'other')");
  return <p>{text}</p>;
}

beforeEach(() => { vi.spyOn(console, "error").mockImplementation(() => {}); set({ project: null, route: { name: "start" } }); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("защита от падения экрана", () => {
  it("экран падает: вместо пустоты сообщение, меню живо и нажимается", async () => {
    const { Boundary } = await import("./Boundary");
    const menu = vi.fn();
    render(<div><nav><button onClick={menu}>Источники</button></nav><main><Boundary kind="screen"><Bomb boom /></Boundary></main></div>);
    expect(screen.getByRole("alert").textContent).toContain("Этот экран не открылся");
    expect(screen.getByRole("button", { name: "Повторить" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "На главную" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Источники" }));
    expect(menu).toHaveBeenCalledTimes(1);
  });
  it("подробности — только имя и сообщение ошибки, без стека", async () => {
    const { Boundary } = await import("./Boundary");
    render(<Boundary kind="screen"><Bomb boom /></Boundary>);
    const det = screen.getByText(/TypeError: Cannot read properties/);
    expect(det.closest("details")).toBeTruthy();
    expect(det.textContent).not.toMatch(/\bat \w|\.tsx?:\d+/);
  });
  it("«Повторить» рисует экран заново, когда причина ушла", async () => {
    const { Boundary } = await import("./Boundary");
    let boom = true;
    function Flaky() { return <Bomb boom={boom} text="экран открылся" />; }
    render(<Boundary kind="screen"><Flaky /></Boundary>);
    expect(screen.getByRole("alert")).toBeTruthy();
    boom = false;
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(screen.getByText("экран открылся")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("другой экран снимает сообщение: рамка сбрасывается при смене ключа", async () => {
    const { Boundary } = await import("./Boundary");
    function Host() {
      const [r, setR] = useState("a");
      return <div><button onClick={() => setR("b")}>Другой экран</button><Boundary kind="screen" resetKey={r}><Bomb boom={r === "a"} text="экран b" /></Boundary></div>;
    }
    render(<Host />);
    expect(screen.getByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Другой экран" }));
    expect(screen.getByText("экран b")).toBeTruthy();
  });
  it("«На главную» ведёт на главную проекта, без проекта на первый экран", async () => {
    const { Boundary } = await import("./Boundary");
    const { getState } = await import("../store/store");
    set({ project: { path: "P", name: "n", sources: [], analyses: [], dashboards: [], questions: 0 } as never, route: { name: "sources" } });
    render(<Boundary kind="screen"><Bomb boom /></Boundary>);
    fireEvent.click(screen.getByRole("button", { name: "На главную" }));
    expect(getState().route.name).toBe("home");
  });
  it("падает панель: сообщение внутри панели, остальное на месте", async () => {
    const { Boundary } = await import("./Boundary");
    const closed = vi.fn();
    render(<div><p>середина экрана</p><aside><Boundary kind="panel" onClose={closed}><Bomb boom /></Boundary></aside></div>);
    expect(screen.getByText("середина экрана")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Эта часть окна не открылась");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
    expect(closed).toHaveBeenCalled();
  });
  it("внешняя защита: сообщение и «Перезагрузить окно»", async () => {
    const { Boundary } = await import("./Boundary");
    render(<Boundary kind="app"><Bomb boom /></Boundary>);
    expect(screen.getByRole("button", { name: "Перезагрузить окно" })).toBeTruthy();
    expect(screen.getByText("Окно программы остановилось")).toBeTruthy();
  });
  it("экран с подписью неизвестного типа от службы не падает вообще", async () => {
    const { typeLabel } = await import("../i18n");
    function Cols() { return <ul>{["bigint", "numeric(12,2)", "uuid"].map((x) => <li key={x}>{typeLabel(x)}</li>)}</ul>; }
    const { Boundary } = await import("./Boundary");
    render(<Boundary kind="screen"><Cols /></Boundary>);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getAllByText("Другое")).toHaveLength(3);
  });
});

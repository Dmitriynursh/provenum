// @vitest-environment jsdom
import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { Grip } from "../screens/Frame";
import { getPanels, rWidth, resetPanels } from "../lib/panels";
import { Dot, dotShape } from "./kit";
import { setLang } from "../i18n";

describe("ручка панели", () => {
  beforeEach(() => { localStorage.clear(); resetPanels(); setLang("ru"); document.body.innerHTML = ""; Object.defineProperty(window, "innerWidth", { value: 1536, configurable: true }); });
  afterEach(cleanup);

  it("стрелки с клавиатуры двигают на 16, двойной щелчок возвращает обычную ширину", () => {
    const { getByRole } = render(<div id="win" style={{ width: 1536 }}><Grip side="R" rkey="talk" rightShown cls="gr" /></div>);
    const g = getByRole("separator", { name: /Ширина правой панели/ });
    expect(g.getAttribute("aria-valuenow")).toBe("340");
    fireEvent.keyDown(g, { key: "ArrowLeft" }); // правая панель шире, когда ручку двигают влево
    expect(rWidth("talk")).toBe(356);
    fireEvent.keyDown(g, { key: "ArrowRight" });
    fireEvent.keyDown(g, { key: "ArrowRight" });
    expect(rWidth("talk")).toBe(324);
    fireEvent.doubleClick(g);
    expect(rWidth("talk")).toBe(340);
  });

  it("стрелками не спрячешь: нижний предел 280", () => {
    const { getByRole } = render(<div id="win"><Grip side="R" rkey="talk" rightShown cls="gr" /></div>);
    const g = getByRole("separator");
    for (let i = 0; i < 10; i++) fireEvent.keyDown(g, { key: "ArrowRight" });
    expect(rWidth("talk")).toBe(280);
    expect(getPanels().hR).toBe(false);
  });
});

describe("точка источника", () => {
  it("состояние различается формой", () => {
    expect(dotShape("clean")).toBe("ok");      // полная
    expect(dotShape("accepted")).toBe("acc");  // полная, отличается кольцом и подписью
    expect(dotShape("warning")).toBe("warn");  // половина
    expect(dotShape("not_checked")).toBe("no");// пустая
    expect(dotShape("stale")).toBe("no");      // устаревшее не выглядит проверенным
    expect(dotShape("blocked")).toBe("bad");   // перечёркнутая
  });
  it("у каждой точки есть имя для чтеца экрана", () => {
    setLang("ru");
    const { getByRole, rerender } = render(<Dot state="clean" />);
    expect(getByRole("img").getAttribute("aria-label")).toBe("Проверено");
    rerender(<Dot state="accepted" />);
    expect(getByRole("img").getAttribute("aria-label")).toBe("Принято вами");
    rerender(<Dot state="stale" />);
    expect(getByRole("img").getAttribute("aria-label")).toBe("Устарело");
    rerender(<Dot state="blocked" hasResult />);
    expect(getByRole("img").getAttribute("aria-label")).toBe("Верить нельзя");
    rerender(<Dot state="warning" label="Верить с оговоркой" />);
    expect(getByRole("img").getAttribute("aria-label")).toBe("Верить с оговоркой");
  });
});

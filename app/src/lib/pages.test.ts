import { describe, expect, it } from "vitest";
import type { Tile } from "../api/types";
import { addPage, adopt, copyPage, movePage, pageOf, removePage, tidy, tilesOn, putBack } from "./pages";

const T = (id: string, y: number, h = 3, page?: string, x = 0, w = 6) => ({ id, at: { x, y, w, h }, ...(page ? { page } : {}) }) as Tile;
describe("страницы дашборда", () => {
  it("первая добавленная страница сохраняет прежние плитки на первой", () => {
    const d = addPage({ tiles: [T("a", 0)], pages: [] }, "Страница 1", "Страница 2");
    expect(d.pages.map((p) => p.title)).toEqual(["Страница 1", "Страница 2"]);
    expect(tilesOn(d.tiles, d.pages, d.pages[0]!.id).map((x) => x.id)).toEqual(["a"]);
    expect(tilesOn(d.tiles, d.pages, d.page)).toEqual([]);
  });
  const two = { pages: [{ id: "p1", title: "1" }, { id: "p2", title: "2" }], tiles: [T("a", 0), T("b", 0, 3, "p2")] };
  it("перестановка не уносит плитку без страницы на другую", () => {
    const d = movePage(two, "p2", -1);
    expect(d.pages.map((p) => p.id)).toEqual(["p2", "p1"]);
    expect(pageOf(d.tiles[0]!, d.pages)).toBe("p1");
    expect(movePage(two, "p1", -1)).toBe(two);
  });
  it("копия получает свои номера плиток и встаёт рядом", () => {
    const d = copyPage(two, "p1", "1 копия");
    expect(d.pages.map((p) => p.id)).toEqual(["p1", "p3", "p2"]);
    expect(new Set(d.tiles.map((x) => x.id)).size).toBe(3);
    expect(tilesOn(d.tiles, d.pages, "p3")).toHaveLength(1);
  });
  it("удаление первой страницы не переносит её плитки на соседнюю", () => {
    const d = removePage(two, "p1");
    expect(d.tiles.map((x) => x.id)).toEqual(["b"]);
  });
  it("пустые строки убираются, числа прежних дашбордов сжимаются", () => {
    expect(tidy([T("a", 0), T("b", 5)]).map((x) => x.at.y)).toEqual([0, 3]);
    const old = [T("n1", 0, 3), T("n2", 0, 3, undefined, 6), T("c", 3, 4)];
    expect(adopt(old, (x) => x.id.startsWith("n")).map((x) => [x.at.y, x.at.h])).toEqual([[0, 2], [0, 2], [2, 4]]);
    expect(adopt([T("n", 0, 4), T("c", 0, 4, undefined, 6)], (x) => x.id === "n")[0]!.at.h).toBe(4);
  });
  it("«Отменить» возвращает только удалённое: добавленное и изменённое после удаления остаётся", () => {
    const was = { tiles: [T("t1", 0, 2, "p1"), T("t2", 0, 2, "p2"), T("t3", 2, 2, "p2")], pages: [{ id: "p1", title: "А" }, { id: "p2", title: "Б" }] };
    const cut = removePage(was, "p2");
    const later = { tiles: [{ ...cut.tiles[0]!, title: "Новое имя" }, T("t2", 2, 2, "p1")], pages: [{ id: "p1", title: "Первая" }] };
    const r = putBack(later, was, ["t2", "t3"], "p2");
    expect(r.pages).toEqual([{ id: "p1", title: "Первая" }, { id: "p2", title: "Б" }]);
    expect(r.tiles.map((x) => [x.id, x.page])).toEqual([["t1", "p1"], ["t2", "p1"], [r.back[0], "p2"], ["t3", "p2"]]);
    expect(r.back[0]).not.toBe("t2"); // номер занят новой плиткой
    expect(r.tiles[0]!.title).toBe("Новое имя");
  });
});

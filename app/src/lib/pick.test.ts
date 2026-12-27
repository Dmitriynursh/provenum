import { describe, expect, it } from "vitest";
import type { TableCard } from "../api/types";
import { buildRows, canPick, favoriteHome, firstIndex, isFavorite, layout, mentionAt, nextIndex, schemaOf, selectSql, shortName, windowRange } from "./pick";

const card = (name: string, over: Partial<TableCard> = {}): TableCard => ({ name, source: "s1", rows: 10, comment: "", selected: true, access: true, learned: "no", columns: 3, ...over });
const sources = [{ id: "s1", name: "База", kind: "postgres" as const, favorites: [] as string[] }, { id: "s2", name: "Архив", kind: "postgres" as const, favorites: [] as string[] }, { id: "f1", name: "план.xlsx", kind: "file" as const, favorites: [] as string[] }];
const label = (id: string) => (id === "local" ? "Файлы проекта" : sources.find((s) => s.id === id)?.name ?? id);

describe("подсказка по @", () => {
  it("@ в начале и после пробела открывает подсказку, слово после @ — запрос", () => {
    expect(mentionAt("@", 1)).toEqual({ start: 0, query: "" });
    expect(mentionAt("сколько в @ord", 14)).toEqual({ start: 10, query: "ord" });
    expect(mentionAt("(@sales.o", 9)).toEqual({ start: 1, query: "sales.o" });
  });
  it("почта вида a@b подсказку не открывает", () => {
    expect(mentionAt("пишите на a@b", 13)).toBeNull();
    expect(mentionAt("ivan@example.com", 16)).toBeNull();
  });
  it("слово закончилось пробелом или курсор ушёл от @ — подсказки нет", () => {
    expect(mentionAt("@orders и ещё", 13)).toBeNull();
    expect(mentionAt("текст @orders", 5)).toBeNull();
  });
});

describe("список выбора", () => {
  it("схема и короткое имя; у имени без точки схемы нет", () => {
    expect(schemaOf("sales.orders")).toBe("sales");
    expect(shortName("sales.orders")).toBe("orders");
    expect(schemaOf("orders")).toBe("");
  });
  it("избранное: сама таблица или вся схема", () => {
    expect(isFavorite(["sales.orders"], "sales.orders")).toBe(true);
    expect(isFavorite(["sales.*"], "sales.items")).toBe(true);
    expect(isFavorite(["sales.*"], "ref.items")).toBe(false);
  });
  it("избранное стоит первым, потом группы по схемам; невыбранные при подключении не показываются", () => {
    const src = [{ ...sources[0]!, favorites: ["ref.branches"] }];
    const rows = buildRows([card("sales.orders"), card("ref.branches"), card("sales.items"), card("sales.x", { selected: false })], src, label, null);
    expect(rows.map((r) => (r.kind === "head" ? `#${r.title || "fav"}` : r.card.name))).toEqual(["#fav", "ref.branches", "#ref", "ref.branches", "#sales", "sales.orders", "sales.items"]);
    expect(rows.filter((r) => r.kind === "table" && r.fav).length).toBe(2);
  });
  it("таблицы другого источника помечены: смешивать нельзя", () => {
    const rows = buildRows([card("a.t1"), card("b.t2", { source: "s2" })], sources, label, "s1");
    const t = rows.filter((r): r is Extract<typeof r, { kind: "table" }> => r.kind === "table");
    expect(t.find((r) => r.card.name === "a.t1")!.other).toBe(false);
    expect(t.find((r) => r.card.name === "b.t2")!.other).toBe(true);
    expect(canPick(t.find((r) => r.card.name === "b.t2")!)).toBe(false);
  });
  it("нет доступа: видно, но выбрать нельзя", () => {
    const rows = buildRows([card("hr.salaries", { access: false })], sources, label, null);
    const r = rows.find((x) => x.kind === "table")!;
    expect(r.kind === "table" && r.closed).toBe(true);
    expect(r.kind === "table" && canPick(r)).toBe(false);
  });
  it("файлы: имя с точкой не делится на схему, группа одна «Файлы проекта»", () => {
    const rows = buildRows([card("Заявки 2026.xlsx, Лист1", { source: "local" }), card("план.xlsx, План", { source: "local" })], sources, label, null);
    expect(rows[0]).toMatchObject({ kind: "head", title: "Файлы проекта" });
    expect(rows).toHaveLength(3);
  });
  it("избранное файлов хранится у первого файла проекта", () => {
    expect(favoriteHome(sources, "local")).toBe("f1");
    expect(favoriteHome(sources, "s2")).toBe("s2");
    expect(favoriteHome(sources, "нет")).toBeNull();
  });
});

describe("три тысячи таблиц", () => {
  const cards = Array.from({ length: 3000 }, (_, i) => card(`sch${String(i % 30).padStart(2, "0")}.t${i}`));
  it("рисуется только видимая часть", () => {
    const rows = buildRows(cards, sources, label, null);
    const { tops, total } = layout(rows, 50, 32);
    expect(rows.length).toBe(3030);
    const w = windowRange(tops, total, 0, 300);
    expect(w.to - w.from).toBeLessThan(20);
    const mid = windowRange(tops, total, total / 2, 300);
    expect(mid.from).toBeGreaterThan(1000);
    expect(mid.to - mid.from).toBeLessThan(20);
    const end = windowRange(tops, total, total, 300);
    expect(end.to).toBe(rows.length);
  });
  it("стрелки пропускают заголовки и не выходят за края", () => {
    const rows = buildRows(cards.slice(0, 40), sources, label, null);
    const first = firstIndex(rows);
    expect(rows[first]!.kind).toBe("table");
    expect(nextIndex(rows, first, -1)).toBe(first);
    const second = nextIndex(rows, first, 1);
    expect(rows[second]!.kind).toBe("table");
    let i = first, guard = 0;
    while (nextIndex(rows, i, 1) !== i && guard++ < 100) i = nextIndex(rows, i, 1);
    expect(rows[i]!.kind).toBe("table");
    expect(nextIndex(rows, i, 1)).toBe(i);
  });
});

describe("«Новый анализ»: выборка", () => {
  it("колонки перечислены, есть предел; необычные имена в кавычках", () => {
    expect(selectSql("sales.orders", ["order_id", "ordered_at"], 1000)).toBe("SELECT order_id, ordered_at\nFROM sales.orders\nLIMIT 1000");
    expect(selectSql("Продажи", ["Дата заказа", "Сумма"])).toBe('SELECT "Дата заказа", "Сумма"\nFROM "Продажи"\nLIMIT 1000');
  });
});

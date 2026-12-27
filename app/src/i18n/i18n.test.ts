import { describe, expect, it, vi } from "vitest";
import { en } from "./en";
import { ru } from "./ru";
import { setLang, t, tp, typeLabel } from "./index";

describe("тексты", () => {
  it("ключи ru и en совпадают", () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(ru).sort());
  });
  it("подстановки есть в обоих языках", () => {
    for (const k of Object.keys(ru) as (keyof typeof ru)[]) {
      const f = (e: unknown) => (typeof e === "string" ? [e] : Object.values(e as object)).join(" ");
      const vars = (s: string) => [...new Set(s.match(/\{\w+\}/g) ?? [])].sort().join();
      expect(vars(f(en[k])), String(k)).toBe(vars(f(ru[k])));
    }
  });
  it("нет отраслевых слов в интерфейсе", () => {
    const text = JSON.stringify(ru).toLowerCase();
    for (const w of ["выручк", "клиник", "пациент", "заказ", "склад", "филиал", "реклам"]) expect(text, w).not.toContain(w);
  });
  it("склонение", () => {
    setLang("ru");
    expect(tp("common.rows", 1)).toBe("1 строка");
    expect(tp("common.rows", 3)).toBe("3 строки");
    expect(tp("common.rows", 11)).toBe("11 строк");
    expect(tp("common.rows", 21)).toBe("21 строка");
    setLang("en");
    expect(tp("common.rows", 1)).toBe("1 row");
    expect(tp("common.rows", 2)).toBe("2 rows");
    expect(t("common.back")).toBe("Back");
    setLang("ru");
  });
});

describe("неизвестный ключ не роняет экран", () => {
  it("t и tp возвращают сам ключ", () => {
    setLang("ru");
    expect(t("нет.такого" as never)).toBe("нет.такого");
    expect(tp("нет.такого.тоже" as never, 3)).toBe("нет.такого.тоже");
    expect(t(`type.${"bigint"}` as never)).toBe("type.bigint");
  });
  it("в разработке пишет в консоль один раз на ключ", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    t("один.ключ" as never); t("один.ключ" as never); tp("один.ключ" as never, 2);
    t("другой.ключ" as never);
    expect(warn.mock.calls.filter((c) => String(c[0]).includes("один.ключ"))).toHaveLength(1);
    expect(warn.mock.calls.filter((c) => String(c[0]).includes("другой.ключ"))).toHaveLength(1);
    warn.mockRestore();
  });
  it("подпись типа колонки: известный тип, иначе «Другое»", () => {
    setLang("ru");
    expect(typeLabel("integer")).toBe("Целое число");
    for (const x of ["bigint", "numeric(12,2)", "character varying(50)", "timestamp without time zone", "uuid", "jsonb", "", undefined]) expect(typeLabel(x), String(x)).toBe("Другое");
    setLang("en");
    expect(typeLabel("bigint")).toBe("Other");
    setLang("ru");
  });
  it("ключей изучения и падения экрана в двух языках одинаково и нет ключей прежнего экрана изучения", () => {
    for (const k of ["learn.title", "learn.s1", "learn.later", "learn.skip", "learn.note"]) expect(k in ru, k).toBe(false);
    for (const k of ["lz.no", "lz.yes", "lz.partial", "lz.now", "lz.retry", "crash.title", "crash.reload", "db.url.bad", "db.swapped", "connected.db"]) expect(k in ru && k in en, k).toBe(true);
  });
});

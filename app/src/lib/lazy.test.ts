import { describe, expect, it } from "vitest";
import { latestOnly, once } from "./lazy";
import { defaultSource } from "./params";

describe("проект создаётся один раз", () => {
  it("повтор после отказа импорта и двойной щелчок используют тот же проект", async () => {
    let created = 0;
    const p = once(async () => { created++; await new Promise((r) => setTimeout(r, 5)); return `C:\\Проекты\\Новый проект`; });
    const [a, b] = await Promise.all([p.get(), p.get()]); // двойной щелчок
    expect(a).toBe(b);
    // служба отказала в импорте, человек исправил ответ и нажал ещё раз
    expect(await p.get()).toBe(a);
    expect(created).toBe(1);
  });
  it("если само создание не удалось, следующая попытка пробует снова", async () => {
    let n = 0;
    const p = once(async () => { n++; if (n === 1) throw new Error("нет места"); return "path"; });
    await expect(p.get()).rejects.toThrow();
    expect(await p.get()).toBe("path");
    expect(n).toBe(2);
  });
  it("null (создание отменено) не запоминается", async () => {
    let n = 0;
    const p = once(async () => (++n === 1 ? null : "ok"));
    expect(await p.get()).toBeNull();
    expect(await p.get()).toBe("ok");
  });
});

describe("источник нового запроса", () => {
  it("база, если есть; только файлы дают local; пусто без источников", () => {
    expect(defaultSource([{ id: "f1", kind: "file" }, { id: "s1", kind: "postgres" }])).toBe("s1");
    expect(defaultSource([{ id: "f1", kind: "file" }])).toBe("local");
    expect(defaultSource([])).toBeUndefined();
  });
});

describe("подписи", () => {
  it("список без label подписан именем, период без псевдонима таблицы", async () => {
    const { paramLabel } = await import("../i18n");
    const { periodColumn } = await import("./params");
    expect(paramLabel({ name: "branch", type: "list" })).toBe("Параметр «branch»"); // подписи нет: прямо говорим, что это имя параметра
    expect(paramLabel({ name: "branch", type: "list", label: "Филиал" })).toBe("Филиал");
    expect(periodColumn("o.ordered_at")).toBe("ordered_at");
    expect(periodColumn("ordered_at")).toBe("ordered_at");
  });
});

describe("только последний осмотр файла", () => {
  it("медленный ответ на прежний ответ человека отбрасывается", async () => {
    const g = latestOnly();
    const shown: string[] = [];
    const run = async (answer: string, ms: number) => { const mine = g.next(); await new Promise((r) => setTimeout(r, ms)); if (g.isCurrent(mine)) shown.push(answer); };
    await Promise.all([run("первый, медленный", 30), run("второй, быстрый", 5)]);
    expect(shown).toEqual(["второй, быстрый"]);
  });
});

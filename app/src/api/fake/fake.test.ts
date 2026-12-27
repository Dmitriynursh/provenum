import { describe, expect, it } from "vitest";
import type { Analysis, Passport, Project, ResultPage } from "../types";
import { FakeCore } from "./index";

const events: unknown[] = [];
const core = new FakeCore((e) => events.push(e));
const h = <T,>(m: string, p: object = {}) => core.handle(m as never, p as never) as Promise<T>;
const path = [...core.projects.keys()][0]!;

describe("поддельное ядро", () => {
  it("список проектов и открытие", async () => {
    const info = await h<{ projects: unknown[] }>("app.info");
    expect(info.projects).toHaveLength(3);
    const p = await h<Project>("project.open", { path });
    expect(p.analyses.length).toBeGreaterThanOrEqual(3);
    expect(p.questions).toBe(2);
  });
  it("повтор opId возвращает прежний ответ и не выполняется заново", async () => {
    const a = await h<Project>("project.rename", { project: path, name: "Имя 1", opId: "x1" });
    const b = await h<Project>("project.rename", { project: path, name: "Имя 2", opId: "x1" });
    expect(b.name).toBe(a.name);
    expect(core.projects.get(path)!.card.name).toBe("Имя 1");
  });
  it("миллион строк: страница, сортировка по убыванию, отбор", async () => {
    const a = await h<Analysis>("analysis.get", { project: path, analysis: "orders" });
    const ref = a.steps[0]!.result!.ref;
    const first = await h<ResultPage>("result.page", { project: path, ref, offset: 0, limit: 5 });
    expect(first.total).toBe(1_000_000);
    expect(first.rows).toHaveLength(5);
    const sorted = await h<ResultPage>("result.page", { project: path, ref, offset: 0, limit: 3, sort: { column: "номер", desc: true } });
    expect(sorted.rows[0]![0]).toBe(1_000_000);
    const filtered = await h<ResultPage>("result.page", { project: path, ref, offset: 0, limit: 3, filter: "USD" });
    expect(filtered.total).toBeLessThan(1_000_000);
    expect(filtered.rows.every((r) => r.includes("USD"))).toBe(true);
    const big = await h<ResultPage>("result.page", { project: path, ref, offset: 999_990, limit: 5000 });
    expect(big.rows).toHaveLength(10);
  });
  it("ответ на вопрос о дате меняет числа и снимает оговорку", async () => {
    const before = await h<Analysis>("analysis.get", { project: path, analysis: "doc" });
    expect(before.state).toBe("warning");
    await h("knowledge.answer", { project: path, question: "q-date", option: "1" });
    // затронутые шаги помечены устаревшими и сами не пересчитываются: пересчёт запускает человек
    const stale = await h<Analysis>("analysis.get", { project: path, analysis: "doc" });
    expect(stale.steps.some((s) => s.stale)).toBe(true);
    const lq = await h<{ questions: { id: string; answer: { option: string; changed: string[] } | null }[] }>("knowledge.list", { project: path });
    expect(lq.questions.find((q) => q.id === "q-date")!.answer!.changed.length).toBeGreaterThan(0);
    const sp = await h<Passport>("result.passport", { project: path, ref: stale.steps[1]!.result!.ref, column: "изменение", key: { филиал: "Астана" } });
    expect(sp.verdict).toMatch(/^Устарело/); // «Можно верить» только после пересчёта
    expect(sp.state).toBe("not_checked");
    await h("step.run", { project: path, analysis: "doc" });
    let after = stale;
    for (let i = 0; i < 40 && after.state !== "clean"; i++) { await new Promise((r) => setTimeout(r, 250)); after = await h<Analysis>("analysis.get", { project: path, analysis: "doc" }); }
    expect(after.state).toBe("clean");
    const pass = await h<Passport>("result.passport", { project: path, ref: after.steps[1]!.result!.ref, column: "изменение", key: { филиал: "Астана" } });
    expect(pass.assumptions).toHaveLength(0);
    expect(pass.value).toBe("-38.7");
  });
  it("изменение запроса помечает нижние шаги устаревшими и снимает «так и надо»", async () => {
    const a = await h<Analysis>("step.save", { project: path, analysis: "doc", step: { id: "a", kind: "sql", sql: "SELECT 1" } });
    expect(a.steps.find((s) => s.id === "b")!.stale).toBe(true);
    expect(a.steps.find((s) => s.id === "a")!.state).toBe("not_checked");
  });
  it("ошибка запроса несёт место в тексте", async () => {
    await h("step.save", { project: path, analysis: "doc", step: { id: "a", kind: "sql", sql: "SELECT ошибка" } });
    await h("step.run", { project: path, analysis: "doc", step: "a" });
    await new Promise((r) => setTimeout(r, 900));
    const a = await h<Analysis>("analysis.get", { project: path, analysis: "doc" });
    expect(a.steps.find((s) => s.id === "a")!.error?.position).toBe(7);
  });
  it("нельзя снять проверки Ч-01 и Ч-18", async () => {
    await expect(h("check.accept", { project: path, analysis: "doc", step: "a", check: "Ч-01", reason: "x" })).rejects.toMatchObject({ code: "not_acceptable" });
  });
});

describe("числа в ответах: одно состояние и рабочий паспорт во всех проектах", () => {
  const fresh = new FakeCore(() => {});
  const hf = <T,>(m: string, pr: object = {}) => fresh.handle(m as never, pr as never) as Promise<T>;
  for (const p of [...fresh.projects.keys()]) {
    it(`проект ${p.split("\\").pop()}`, async () => {
      const h = hf;
      for (const date of [null, "0", "1"]) {
        if (date !== null) await h("knowledge.answer", { project: p, question: "q-date", option: date });
        const proj = await h<Project>("project.get", { project: p });
        for (const card of proj.analyses) {
          const a = await h<Analysis>("analysis.get", { project: p, analysis: card.id });
          const groups = [...a.steps.filter((s) => s.refs).map((s) => ({ refs: s.refs!, text: s })), ...a.conversation.filter((t) => t.answer).map((t) => ({ refs: t.answer!.refs, text: null }))];
          for (const g of groups) {
            const states = new Set<string>();
            for (const r of Object.values(g.refs)) {
              const step = a.steps.find((s) => s.result?.ref === r.result);
              expect(step, "ссылка указывает на шаг с результатом").toBeTruthy();
              expect(r.state).toBe(step!.stale ? "not_checked" : step!.state);
              states.add(r.state!);
              const pass = await h<Passport>("result.passport", { project: p, ref: r.result, column: r.column, key: r.key });
              expect(pass.verdict).toBeTruthy();
              expect(pass.value, `${r.column} ${JSON.stringify(r.key)}`).not.toBeNull();
              expect(pass.state === "warning").toBe(step!.state === "warning");
            }
            if (g.text) {
              const order = ["blocked", "warning", "not_checked", "accepted", "clean"];
              expect(g.text.state).toBe(order.find((o) => states.has(o)));
            }
          }
        }
      }
    });
  }
  it("паспорт по номеру строки и ровно одно из key и row", async () => {
    const a = await h<Analysis>("analysis.get", { project: path, analysis: "orders" });
    const ref = a.steps[0]!.result!.ref;
    const page = await h<ResultPage>("result.page", { project: path, ref, offset: 0, limit: 3, sort: { column: "номер", desc: true } });
    expect(page.index[0]).toBe(999_999);
    const pass = await h<Passport>("result.passport", { project: path, ref, column: "сумма", row: page.index[0] });
    expect(pass.value).toBe(page.rows[0]![3]);
    await expect(h("result.passport", { project: path, ref, column: "сумма" })).rejects.toMatchObject({ code: "bad_request" });
    await expect(h("result.passport", { project: path, ref, column: "сумма", row: 1, key: {} })).rejects.toMatchObject({ code: "bad_request" });
  });
  it("повторное изучение возвращает номер идущего задания", async () => {
    const a = await h<{ job: string }>("knowledge.scan", { project: path, source: "s1" });
    const b = await h<{ job: string }>("knowledge.scan", { project: path, source: "s1" });
    expect(b.job).toBe(a.job);
  });
});

describe("шаг дат доказан запросом", () => {
  it("date_trunc даёт dateStep и настоящие даты, обычный запрос шага не даёт", async () => {
    const a = await h<Analysis>("analysis.create", { project: path, title: "Даты" });
    const mk = async (sql: string) => {
      const before = (await h<Analysis>("analysis.get", { project: path, analysis: a.id })).steps.length;
      const saved = await h<Analysis>("step.save", { project: path, analysis: a.id, step: { kind: "sql", sql } });
      const id = saved.steps[before]!.id;
      await h("step.run", { project: path, analysis: a.id, step: id });
      await new Promise((r) => setTimeout(r, 700));
      return (await h<Analysis>("analysis.get", { project: path, analysis: a.id })).steps.find((s) => s.id === id)!.result!;
    };
    const m = await mk("SELECT date_trunc('month', d) AS период, sum(x) FROM t GROUP BY 1");
    expect(m.columns[0]!.dateStep).toBe("month");
    const w = await mk("SELECT date_trunc('week', d) AS период FROM t");
    expect(w.columns[0]!.dateStep).toBe("week");
    const plain = await mk("SELECT 1");
    expect(plain.columns.every((c) => c.dateStep === undefined)).toBe(true);
  });
  it("ответ, меняющий колонки: осмотр с answers даёт другие имена, старые колонки в file.import дают conflict", async () => {
    const a = await h<{ columns: { name: string }[]; issues: { reinspect?: boolean }[] }>("file.inspect", { path: "C:\\данные\\Города.csv" });
    expect(a.issues[0]!.reinspect).toBe(true);
    const b = await h<{ columns: { name: string }[]; view: string }>("file.inspect", { path: "C:\\данные\\Города.csv", answers: { layout: "city" } });
    const c = await h<{ columns: { name: string }[]; view: string }>("file.inspect", { path: "C:\\данные\\Города.csv", answers: { layout: "code" } });
    expect(b.columns.map((x) => x.name)).toEqual(["Город", "Сумма"]);
    expect(c.columns.map((x) => x.name)).toEqual(["Код", "Сумма"]);
    const spec = { project: path, path: "C:\\данные\\Города.csv", name: "Города", sheet: null, headerRow: 1, include: true, opId: "r1", answers: { layout: "code" }, columns: b.columns, view: b.view };
    await expect(h("file.import", spec)).rejects.toMatchObject({ code: "conflict" });
    await expect(h("file.import", { ...spec, opId: "r2", columns: c.columns.map((x, i) => (i === 0 ? { ...x, name: "Номер" } : x)), view: c.view })).resolves.toBeTruthy(); // переименованная колонка с верным видом принимается
  });
  it("project.demo: открывается сразу с заданием, готовый проект задания не требует; other-колонка приходит готовым текстом", async () => {
    const first = await h<{ path: string; job: string | null }>("project.demo");
    expect(first.job).toBeTruthy();
    const a = await h<Analysis>("analysis.create", { project: first.path, title: "T", opId: "o-1" });
    await h("step.save", { project: first.path, analysis: a.id, step: { kind: "sql", title: "s", source: "s1", sql: "SELECT now() - interval '32 days'" }, opId: "o-2" });
    const run = await h<{ job: string }>("step.run", { project: first.path, analysis: a.id, opId: "o-3" });
    expect(run.job).toBeTruthy();
  });
  it("вопросы: ответ даёт affected, «Другое» с текстом ничего не устаревает, отмена возвращает вопрос с previous", async () => {
    const c = new FakeCore(() => {});
    const g = <T,>(m: string, pr: object = {}) => c.handle(m as never, pr as never) as Promise<T>;
    const pth = [...c.projects.keys()][1]!;
    type Q = { id: string; answer: { option: string; note?: string; changed: string[] } | null; previous: string | null; options: { id: string; freeText?: boolean }[] };
    const q0 = (await g<{ questions: Q[] }>("knowledge.list", { project: pth })).questions;
    const open = q0.find((x) => !x.answer)!;
    expect(open.options.some((o) => o.freeText)).toBe(true);
    const other = await g<{ affected: number }>("knowledge.answer", { project: pth, question: open.id, option: "other", note: "Считайте по оплате" });
    expect(other.affected).toBe(0);
    const a1 = (await g<{ questions: Q[] }>("knowledge.list", { project: pth })).questions.find((x) => x.id === open.id)!;
    expect(a1.answer!.note).toBe("Считайте по оплате");
    const real = await g<{ affected: number }>("knowledge.answer", { project: pth, question: open.id, option: open.options[0]!.id });
    expect(real.affected).toBeGreaterThan(0);
    const un = await g<{ affected: number }>("knowledge.unanswer", { project: pth, question: open.id });
    expect(un.affected).toBeGreaterThan(0);
    const a2 = (await g<{ questions: Q[] }>("knowledge.list", { project: pth })).questions.find((x) => x.id === open.id)!;
    expect(a2.answer).toBeNull();
    expect(a2.previous).toBeTruthy();
  });
  it("просмотр файла: loaded меняется с ответами, «Итого» отбрасывается", async () => {
    const d0 = await h<{ preview: string[][]; loaded: (string[] | null)[] }>("file.inspect", { path: "C:\\x\\Даты.csv" });
    expect(d0.loaded[0]).toEqual(d0.preview[0]); // без ответа как в файле
    const d1 = await h<{ loaded: (string[] | null)[] }>("file.inspect", { path: "C:\\x\\Даты.csv", answers: { date_order: "day" } });
    expect(d1.loaded[0]![0]).toBe("2024-04-03");
    const d2 = await h<{ loaded: (string[] | null)[] }>("file.inspect", { path: "C:\\x\\Даты.csv", answers: { date_order: "month" } });
    expect(d2.loaded[0]![0]).toBe("2024-03-04");
    const t = await h<{ loaded: (string[] | null)[] }>("file.inspect", { path: "C:\\x\\Итого.csv", answers: { totals: "drop" } });
    expect(t.loaded[2]).toBeNull();
    expect((t as unknown as { previewAt: number[] }).previewAt).toEqual([1, 2, 80]);
    expect((await h<{ loaded: (string[] | null)[] }>("file.inspect", { path: "C:\\x\\Итого.csv", answers: { totals: "keep" } })).loaded[2]).not.toBeNull();
  });
});

import { describe, expect, it } from "vitest";
import type { Analysis, CoreEvent, Project, Source, TableInfo } from "../types";
import { FakeCore } from "./index";

/** Поддельная служба ведёт себя как настоящая: подключили — ни одна таблица не изучена, изучение идёт только по делу. */
function setup() {
  const events: CoreEvent[] = [];
  const core = new FakeCore((e) => events.push(e));
  const h = <T,>(m: string, p: object = {}) => core.handle(m as never, p as never) as Promise<T>;
  const done = async (job: string) => { for (let i = 0; i < 200 && !events.some((e) => e.type === "job.done" && e.job === job); i++) await new Promise((r) => setTimeout(r, 20)); };
  return { core, events, h, done };
}
const connect = async (h: ReturnType<typeof setup>["h"], tablesChosen?: string[]) => {
  const p = await h<Project>("project.create", { name: "Новый", timezone: "UTC" });
  const all = ["sales.orders", "sales.order_items", "ref.branches", "ref.products", "finance.receivables_by_age"];
  const s = await h<Source>("source.connect", { project: p.path, name: "stock", pg: { host: "h", port: 5432, database: "sales", user: "u", ssl: "prefer" }, password: "x", tables: tablesChosen ?? all, trustExtensions: [], acceptWarnings: false });
  return { p, s };
};

describe("поддельная служба: изучение по требованию", () => {
  it("после подключения источник готов, а все таблицы «ещё не изучены»", async () => {
    const { h, events } = setup();
    const { p, s } = await connect(h);
    expect(s.status).toBe("ready");
    expect(s.statusText).not.toMatch(/Изуча/);
    const tb = await h<TableInfo[]>("source.tables", { project: p.path, source: s.id });
    expect(tb.length).toBe(9); // 5 учебных, 2 новые с правом и 2 без права
    expect(tb.every((x) => x.learned === "no" && !x.learnedAt)).toBe(true);
    expect(events.some((e) => e.type === "job.progress")).toBe(false); // само подключение ничего не изучает
  });
  it("тип колонки базы — один из типов окна, название из базы отдельно; у настоящей службы так же", async () => {
    const { h } = setup();
    const { p, s } = await connect(h);
    const cols = (await h<TableInfo[]>("source.tables", { project: p.path, source: s.id })).flatMap((x) => x.columns);
    expect(cols.every((c) => ["text", "integer", "decimal", "float", "date", "datetime", "boolean", "other"].includes(c.type))).toBe(true);
    expect(cols.every((c) => !!c.typeName)).toBe(true);
    expect(cols.some((c) => c.typeName === "bigint")).toBe(true);
  });
  it("невыбранные таблицы приходят с selected: false", async () => {
    const { h } = setup();
    const { p, s } = await connect(h, ["sales.orders", "ref.branches"]);
    const tb = await h<TableInfo[]>("source.tables", { project: p.path, source: s.id });
    expect(tb.filter((x) => x.selected).map((x) => x.name).sort()).toEqual(["ref.branches", "sales.orders"]);
    expect(tb.filter((x) => !x.selected)).toHaveLength(7);
  });
  it("первый запуск шага с таблицей: «Первый раз читаю таблицу …», изучена только эта, остальные нет", async () => {
    const { h, events, done } = setup();
    const { p, s } = await connect(h);
    const a = await h<Analysis>("analysis.create", { project: p.path, title: "А" });
    const saved = await h<Analysis>("step.save", { project: p.path, analysis: a.id, step: { kind: "sql", sql: "select count(*) from sales.orders", source: s.id } });
    const { job } = await h<{ job: string }>("step.run", { project: p.path, analysis: a.id, step: saved.steps[0]!.id });
    await done(job);
    const texts = events.filter((e): e is Extract<CoreEvent, { type: "job.progress" }> => e.type === "job.progress" && e.job === job).map((e) => e.text);
    expect(texts[0]).toMatch(/^Первый раз читаю таблицу sales\.orders/);
    expect(texts.filter((x) => /Первый раз/.test(x))).toHaveLength(1);
    const tb = await h<TableInfo[]>("source.tables", { project: p.path, source: s.id });
    expect(tb.find((x) => x.name === "sales.orders")).toMatchObject({ learned: "yes" });
    expect(tb.find((x) => x.name === "sales.orders")!.learnedAt).toBeTruthy();
    expect(tb.filter((x) => x.name !== "sales.orders").every((x) => x.learned === "no")).toBe(true);
    expect(events.some((e) => e.type === "knowledge.changed")).toBe(true);
    // второй запуск таблицу заново не читает
    const again = await h<{ job: string }>("step.run", { project: p.path, analysis: a.id, step: saved.steps[0]!.id });
    await done(again.job);
    expect(events.filter((e) => e.type === "job.progress" && e.job === again.job && /Первый раз/.test(e.text))).toHaveLength(0);
  });
  it("knowledge.scan с tables изучает именно их; без tables — только уже изученные, а если таких нет, сразу завершается", async () => {
    const { h, done, events } = setup();
    const { p, s } = await connect(h);
    const none = await h<{ job: string }>("knowledge.scan", { project: p.path, source: s.id });
    await done(none.job);
    expect(events.some((e) => e.type === "job.done" && e.job === none.job)).toBe(true);
    expect((await h<TableInfo[]>("source.tables", { project: p.path, source: s.id })).every((x) => x.learned === "no")).toBe(true);
    const one = await h<{ job: string }>("knowledge.scan", { project: p.path, source: s.id, tables: ["ref.branches"] });
    await done(one.job);
    const tb = await h<TableInfo[]>("source.tables", { project: p.path, source: s.id });
    expect(tb.filter((x) => x.learned === "yes").map((x) => x.name)).toEqual(["ref.branches"]);
    await expect(h("knowledge.scan", { project: p.path, source: s.id, tables: ["нет.такой"] })).rejects.toMatchObject({ code: "not_found" });
  });
  it("сорванное изучение — «изучена не полностью» с причинами", async () => {
    const { h, core, done } = setup();
    const { p, s } = await connect(h);
    core.failTables.add("sales.orders");
    const { job } = await h<{ job: string }>("knowledge.scan", { project: p.path, source: s.id, tables: ["sales.orders"] });
    await done(job);
    const t1 = (await h<TableInfo[]>("source.tables", { project: p.path, source: s.id })).find((x) => x.name === "sales.orders")!;
    expect(t1.learned).toBe("partial");
    expect(t1.skipped!.length).toBeGreaterThan(0);
  });
  it("учебный проект изучен целиком; подключение анализов само не создаёт", async () => {
    const { h, core } = setup();
    const demo = [...core.projects.keys()][0]!;
    const tb = await h<TableInfo[]>("source.tables", { project: demo });
    expect(tb.every((x) => x.learned === "yes" && x.selected)).toBe(true);
    const { p } = await connect(h);
    expect((await h<Project>("project.get", { project: p.path })).analyses).toHaveLength(0);
  });
});

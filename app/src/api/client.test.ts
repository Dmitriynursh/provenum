import { beforeEach, describe, expect, it } from "vitest";
import { CoreError, MUTATING, call, newOpId, setTransport, toRpcError, type Transport } from "./client";

const sent: { method: string; params: Record<string, unknown> }[] = [];
const fake: Transport = {
  name: "fake",
  request: async (method, params) => {
    sent.push({ method, params: params as Record<string, unknown> });
    if (method === "project.open") throw { code: "project_missing", message: "нет" };
    return {};
  },
  onEvent: () => () => {}, pickFiles: async () => [], pickSave: async () => null,
};

describe("клиент ядра", () => {
  beforeEach(() => { sent.length = 0; setTransport(fake); });
  it("добавляет opId изменяющим командам", async () => {
    await call("project.rename", { project: "p", name: "n" });
    expect(typeof sent[0]!.params.opId).toBe("string");
  });
  it("не добавляет opId чтению", async () => {
    await call("project.get", { project: "p" });
    expect(sent[0]!.params.opId).toBeUndefined();
  });
  it("номера разные", () => { expect(newOpId()).not.toBe(newOpId()); });
  it("отказ ядра становится CoreError с кодом", async () => {
    await expect(call("project.open", { path: "x" })).rejects.toMatchObject({ rpc: { code: "project_missing" } });
    await expect(call("project.open", { path: "x" })).rejects.toBeInstanceOf(CoreError);
  });
  it("ошибка из JSON-RPC берёт data", () => {
    expect(toRpcError({ code: -32000, message: "x", data: { code: "bad_sql", message: "m", position: 3 } })).toEqual({ code: "bad_sql", message: "m", position: 3 });
    expect(toRpcError("текст").code).toBe("internal");
  });
  it("список изменяющих команд не содержит чтения", () => {
    for (const m of ["project.get", "result.page", "result.passport", "source.test", "knowledge.list", "journal.list", "model.status", "job.cancel", "app.info", "query.check", "analysis.get"]) expect(MUTATING.has(m), m).toBe(false);
    for (const m of ["step.run", "agent.start", "model.configure", "export.create", "dashboard.save"]) expect(MUTATING.has(m), m).toBe(true);
  });
});

import typesSrc from "./types.ts?raw";
describe("список изменяющих команд совпадает с договором", () => {
  it("opId есть ровно у тех команд, что в MUTATING", () => {
    const src = typesSrc;
    const rows = [...src.matchAll(/^\s+"([a-z.]+)": \[(.*)\];/gm)];
    expect(rows.length).toBeGreaterThan(50);
    for (const [, name, body] of rows) {
      const hasOp = /\bOp\b/.test(body!);
      expect(MUTATING.has(name!), name).toBe(hasOp);
    }
  });
});

// Поддельные подключения моделей и внешние инструменты: только для разработки и проверок окна, сети здесь нет.
import type { ListedModel, McpDraft, McpServer, ModelConnection, ModelDraft, ModelKind, ModelPrice, ModelStatus } from "../types";
import { err } from "./engine";
import type { FakeCore } from "./index";

const P = (input: string, cached: string, output: string): ModelPrice => ({ input, cached, output });
const FREE = P("0", "0", "0");
const LISTS: Record<ModelKind, ListedModel[]> = {
  anthropic: [["model-x", "Модель X", P("3.00", "0.30", "15.00")], ["model-mini", "Модель Мини", P("1.00", "0.10", "5.00")], ["model-new", "Модель Новая", null]].map(([id, name, price]) => ({ id, name, price }) as ListedModel),
  openai: Array.from({ length: 9 }, (_, i) => ({ id: `gpt-test-${i + 1}`, name: "", price: P("2.00", "0.20", "10.00") })),
  deepseek: [{ id: "deepseek-test", name: "", price: P("0.28", "0.03", "0.42") }],
  local: [{ id: "local-small", name: "", price: FREE }, { id: "local-big", name: "", price: FREE }],
  custom: [{ id: "server-model", name: "", price: null }],
};
const NEEDS_KEY = ["anthropic", "openai", "deepseek"];
const priceOf = (k: ModelKind, id: string) => (k === "local" ? FREE : LISTS[k].find((x) => x.id === id)?.price ?? null);

/** Модель, заданная старым способом (одно подключение), показывается как подключение. */
export function withConnections(m: ModelStatus): ModelStatus {
  if (m.connections) return m;
  if (!m.model) return { ...m, connections: [], active: null };
  const c: ModelConnection = { id: "main", kind: m.provider === "openai_compat" ? "custom" : "anthropic", name: "", baseUrl: m.baseUrl, hasKey: m.hasKey, models: [{ id: m.model, price: m.price ?? P("3.00", "0.30", "15.00"), ownPrice: false, tested: m.tested, missing: m.configured ? [] : ["key"] }] };
  return { ...m, connections: [c], active: { connection: "main", model: m.model } };
}
function put(core: FakeCore, connections: ModelConnection[], active: ModelStatus["active"]): ModelStatus {
  const c = connections.find((x) => x.id === active?.connection), one = c?.models.find((x) => x.id === active?.model);
  core.model = { ...core.model, connections, active: one ? active! : null, configured: !!one && one.missing.length === 0, provider: c ? (c.kind === "anthropic" ? "anthropic" : "openai_compat") : null, model: one?.id ?? null, baseUrl: c?.baseUrl ?? null, hasKey: !!c?.hasKey, tested: !!one?.tested, missing: one ? one.missing : ["model"], price: one?.price ?? null };
  return core.model;
}
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function modelMethods(core: FakeCore) {
  const now = () => withConnections(core.model);
  return {
    "model.status": () => now(),
    "model.save": (p: ModelDraft) => {
      const m = now(), old = m.connections!.find((c) => c.id === p.id), kind = old?.kind ?? p.kind, hasKey = !!p.key || !!old?.hasKey;
      const id = old?.id ?? `c${++core.seq}`;
      const c: ModelConnection = { id, kind, name: p.name ?? "", baseUrl: p.baseUrl ?? null, hasKey, models: p.models.map((x) => { const price = x.price ?? priceOf(kind, x.id); return { id: x.id, price, ownPrice: !!x.price, tested: false, missing: [...(NEEDS_KEY.includes(kind) && !hasKey ? ["key"] : []), ...(price ? [] : ["price"])] }; }) };
      return put(core, old ? m.connections!.map((x) => (x.id === id ? c : x)) : [...m.connections!, c], m.active ?? { connection: id, model: c.models[0]!.id });
    },
    "model.use": (p: { connection: string; model: string }) => put(core, now().connections!, p),
    "model.remove": (p: { connection: string }) => {
      const m = now(), left = m.connections!.filter((c) => c.id !== p.connection);
      return put(core, left, m.active?.connection === p.connection ? (left[0] ? { connection: left[0].id, model: left[0].models[0]!.id } : null) : m.active!);
    },
    "model.limits": (p: { turnLimit: string; monthLimit: string }) => (core.model = { ...now(), ...{ turnLimit: p.turnLimit, monthLimit: p.monthLimit } }),
    "model.list": async (p: { kind: ModelKind; key?: string }) => { await sleep(150); if (p.key === "bad") throw err("model_auth", "Поставщик не принял ключ", { hint: "Проверьте ключ." }); return { models: LISTS[p.kind] }; },
    "model.local": async () => { await sleep(150); return { servers: [{ name: "Ollama", baseUrl: "http://127.0.0.1:11434/v1", models: LISTS.local }] }; },
    "model.test": async (p: { connection?: string; model?: string }) => {
      await sleep(300);
      const m = now(), a = p.connection ? { connection: p.connection, model: p.model! } : m.active;
      if (!m.connections!.some((c) => c.id === a?.connection)) throw err("no_key", "Ключ не задан");
      return put(core, m.connections!.map((c) => (c.id === a!.connection ? { ...c, models: c.models.map((x) => (x.id === a!.model ? { ...x, tested: true } : x)) } : c)), m.active!);
    },
  };
}

export function mcpMethods(core: FakeCore) {
  const servers: McpServer[] = [];
  const one = (id: string) => servers.find((s) => s.id === id) ?? (() => { throw err("not_found", "Подключения нет"); })();
  const all = () => ({ servers: JSON.parse(JSON.stringify(servers)) as McpServer[] });
  return {
    "mcp.list": all,
    "mcp.save": (p: McpDraft) => {
      const old = p.id ? one(p.id) : null;
      const s: McpServer = { id: old?.id ?? `x${++core.seq}`, name: p.name, kind: p.kind, on: p.on ?? true, command: p.command ?? "", args: p.args ?? [], url: p.url ?? "", envNames: Object.keys(p.env ?? {}), hasKey: !!p.key || !!old?.hasKey, tools: old?.tools ?? [] };
      if (old) servers[servers.indexOf(old)] = s; else servers.push(s);
      return { ...all(), id: s.id };
    },
    "mcp.remove": (p: { id: string }) => { servers.splice(servers.indexOf(one(p.id)), 1); return all(); },
    "mcp.tools": (p: { id: string; on: string[] }) => { one(p.id).tools.forEach((x) => { x.on = p.on.includes(x.name); x.changed = false; }); return all(); },
    "mcp.check": async (p: { id: string }) => {
      await sleep(200);
      const s = one(p.id);
      if (/fail/.test(s.command)) throw err("mcp_error", "Программа не запустилась", { hint: "Проверьте команду." });
      s.tools = [["wiki_search", "Поиск в справочнике", "Ищет статьи по словам"], ["wiki_page", "Страница справочника", "Открывает статью по номеру"]].map(([name, title, description]) => ({ name: name!, title: title!, description: description!, on: s.tools.find((x) => x.name === name)?.on ?? false, changed: false }));
      return all();
    },
  };
}

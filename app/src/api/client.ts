// Связь окна с ядром. Три способа: оболочка Tauri, поддельное ядро (только разработка), мост разработки по WebSocket.
import { t } from "../i18n";
import type { CoreEvent, Method, Methods, RpcError } from "./types";

export type Params<M extends Method> = Omit<Methods[M][0], "opId">;
export type Result<M extends Method> = Methods[M][1];

export interface Transport {
  readonly name: "tauri" | "fake" | "bridge";
  request(method: string, params: unknown): Promise<unknown>;
  onEvent(cb: (e: CoreEvent) => void): () => void;
  pickFiles(kind: "data" | "folder", multiple: boolean): Promise<string[]>;
  pickSave(name: string, extension: string): Promise<string | null>;
  /** Показать папку в проводнике (команда оболочки reveal_path); у других способов связи её нет. */
  reveal?(path: string): Promise<void>;
  onFileDrop?(cb: (paths: string[]) => void, over?: (on: boolean) => void): () => void;
  /** Уведомление Windows; оболочка покажет его, только если окно не на виду. */
  notify?(title: string, body: string): Promise<void>;
  /** Человек закрывает программу: ask решает, можно ли. Оболочка ждёт ответа. */
  onCloseRequest?(ask: () => Promise<boolean>): () => void;
  closeNow?(): Promise<void>;
}

/** Ошибка ядра с постоянным кодом. */
export class CoreError extends Error {
  readonly rpc: RpcError;
  constructor(rpc: RpcError) {
    super(rpc.message);
    this.name = "CoreError";
    this.rpc = rpc;
  }
}

/** Команды, у которых в договоре есть opId. Повтор с тем же номером ядро не выполняет второй раз. */
export const MUTATING: ReadonlySet<string> = new Set([
  "app.settings", "project.create", "project.demo", "project.rename", "project.timezone", "project.trust", "project.forget",
  "source.connect", "source.password", "source.update", "source.remove", "file.import", "file.replace",
  "knowledge.scan", "knowledge.prepare", "knowledge.answer", "knowledge.unanswer", "knowledge.resolve", "knowledge.note", "knowledge.noteDelete",
  "analysis.create", "analysis.update", "analysis.copy", "analysis.delete", "step.save", "step.move", "step.delete", "step.run",
  "edit.undo", "edit.redo", "check.accept", "model.configure", "model.forget", "model.save", "model.use", "model.remove", "model.limits", "mcp.save", "mcp.remove", "mcp.tools",
  "agent.start", "agent.steer", "agent.plan", "agent.stop", "agent.answer", "agent.decide", "agent.undo", "edit.accept", "edit.reject",
  "dashboard.create", "dashboard.save", "dashboard.tile", "dashboard.refresh", "dashboard.copy", "dashboard.delete", "export.create",
  "dashboard.options", "dashboard.build", "diag.save",
]);

let counter = 0;
export function newOpId(): string {
  const rnd = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${rnd}-${++counter}`;
}

export function toRpcError(e: unknown): RpcError {
  if (e instanceof CoreError) return e.rpc;
  if (e && typeof e === "object") {
    const o = e as Record<string, unknown>;
    if (typeof o.code === "string" && typeof o.message === "string") return o as unknown as RpcError;
    if (o.data && typeof o.data === "object") return toRpcError(o.data);
    if (typeof o.message === "string") return { code: "internal", message: o.message };
  }
  if (typeof e === "string") return { code: "internal", message: e };
  return { code: "internal", message: "Unknown error" };
}

let transport: Transport | null = null;
const listeners = new Set<(e: CoreEvent) => void>();
let unsubTransport: (() => void) | null = null;

let starting: Promise<Transport> | null = null;
/** Одна связь на окно: одновременные вызовы ждут одного и того же запуска. */
export function initClient(): Promise<Transport> {
  if (transport) return Promise.resolve(transport);
  return (starting ??= connect().finally(() => { starting = null; }));
}

async function connect(): Promise<Transport> {
  const w = window as unknown as Record<string, unknown>;
  let t: Transport;
  const q = new URLSearchParams(location.search);
  if ("__TAURI_INTERNALS__" in w) {
    t = (await import("./tauri")).createTauriTransport();
  } else if (import.meta.env.DEV && q.has("bridge")) { // только разработка: в сборку мост не попадает
    t = (await import("./bridge")).createBridgeTransport(Number(q.get("bridge")) || 0, q.get("key") ?? "");
  } else if (import.meta.env.VITE_FAKE) {
    t = (await import("./fake")).createFakeTransport();
  } else {
    throw new CoreError({ code: "core_unavailable", message: "No connection to the core" });
  }
  transport = t;
  unsubTransport = t.onEvent((e) => listeners.forEach((l) => l(e)));
  return t;
}

export function setTransport(t: Transport): void {
  unsubTransport?.();
  transport = t;
  unsubTransport = t.onEvent((e) => listeners.forEach((l) => l(e)));
}

export async function call<M extends Method>(method: M, params: Params<M>): Promise<Result<M>> {
  if (!transport) await initClient();
  const p: Record<string, unknown> = { ...(params as object) };
  if (MUTATING.has(method) && p.opId === undefined) p.opId = newOpId();
  try {
    return (await transport!.request(method, p)) as Result<M>;
  } catch (e) {
    throw new CoreError(toRpcError(e));
  }
}

export function onEvent(cb: (e: CoreEvent) => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

export async function pickFiles(kind: "data" | "folder" = "data", multiple = true): Promise<string[]> {
  if (!transport) await initClient();
  return transport!.pickFiles(kind, multiple);
}

/** Показать папку в проводнике. Нет команды оболочки (или окно в браузере): кладём путь в буфер, человек откроет сам. */
export async function showFolder(path: string): Promise<void> {
  try { if (transport?.reveal) { await transport.reveal(path); return; } } catch { /* падаем на копирование пути */ }
  try { await navigator.clipboard?.writeText(path); } catch { /* буфер недоступен */ }
  const { toast } = await import("../store/actions");
  toast(t("nav.folderPath", { path }));
}

export async function pickSave(name: string, extension: string): Promise<string | null> {
  if (!transport) await initClient();
  return transport!.pickSave(name, extension);
}

export function notify(title: string, body: string): void {
  void transport?.notify?.(title, body).catch(() => { /* уведомления выключены в Windows: ответ всё равно виден в окне */ });
}

export function onFileDrop(cb: (paths: string[]) => void, over?: (on: boolean) => void): () => void {
  return transport?.onFileDrop?.(cb, over) ?? (() => {});
}

/** Оболочка сначала спрашивает окно, можно ли закрыть программу. */
export function onCloseRequest(ask: () => Promise<boolean>): () => void {
  let dead = false;
  let un: (() => void) | undefined;
  void initClient().then((c) => { if (!dead) un = c.onCloseRequest?.(ask); }, () => {}); // связи нет: спросит сама оболочка
  return () => { dead = true; un?.(); };
}
export async function closeNow(): Promise<void> { await transport?.closeNow?.(); }

export const transportName = (): string | null => transport?.name ?? null;

/** Перезапуск ядра после core.stopped (команда оболочки). */
export async function restartCore(): Promise<void> {
  const t = transport;
  if (t?.name === "tauri" || t?.name === "bridge") await t.request("__core_restart", {});
}

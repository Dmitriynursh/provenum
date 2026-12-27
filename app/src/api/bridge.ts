// Мост разработки: WebSocket на 127.0.0.1, те же сообщения JSON-RPC, что и между оболочкой и службой.
// Нужен только для проверки окна на настоящем ядре из обычного браузера (app/dev/bridge.mjs).
import type { Transport } from "./client";
import type { CoreEvent } from "./types";

export function createBridgeTransport(port: number, key: string): Transport {
  const url = `ws://127.0.0.1:${port}/?key=${encodeURIComponent(key)}`;
  let ws: WebSocket | null = null;
  let id = 0;
  const waiting = new Map<number, { ok: (v: unknown) => void; fail: (e: unknown) => void }>();
  const subs = new Set<(e: CoreEvent) => void>();
  let opening: Promise<WebSocket> | null = null;

  const open = (): Promise<WebSocket> => {
    if (ws && ws.readyState === WebSocket.OPEN) return Promise.resolve(ws);
    opening ??= new Promise<WebSocket>((resolve, reject) => {
      const s = new WebSocket(url);
      s.onopen = () => {
        ws = s;
        resolve(s);
      };
      s.onerror = () => {
        opening = null;
        reject({ code: "core_unavailable", message: `No connection to ${url}` });
      };
      s.onclose = () => {
        ws = null;
        opening = null;
        subs.forEach((cb) => cb({ type: "core.stopped", reason: "bridge closed" }));
        waiting.forEach((w) => w.fail({ code: "core_stopped", message: "Connection closed" }));
        waiting.clear();
      };
      s.onmessage = (m) => {
        const msg = JSON.parse(String(m.data)) as { id?: number; result?: unknown; error?: { data?: unknown; code?: unknown; message?: string }; method?: string; params?: CoreEvent };
        if (msg.method === "event" && msg.params) return subs.forEach((cb) => cb(msg.params!));
        const w = msg.id != null ? waiting.get(msg.id) : undefined;
        if (!w) return;
        waiting.delete(msg.id!);
        if (msg.error) w.fail(msg.error.data ?? { code: "internal", message: msg.error.message ?? "error" });
        else w.ok(msg.result);
      };
    });
    return opening;
  };

  return {
    name: "bridge",
    async request(method, params) {
      const s = await open();
      return new Promise((ok, fail) => {
        const n = ++id;
        waiting.set(n, { ok, fail });
        s.send(JSON.stringify({ jsonrpc: "2.0", id: n, method, params }));
      });
    },
    onEvent(cb) {
      subs.add(cb);
      void open().catch(() => {});
      return () => subs.delete(cb);
    },
    async pickFiles(kind) {
      const v = window.prompt(kind === "folder" ? "Folder path" : "File path (full)");
      return v ? [v] : [];
    },
    async pickSave(name, extension) {
      const v = window.prompt("Save as", `${name}.${extension}`);
      return v || null;
    },
  };
}

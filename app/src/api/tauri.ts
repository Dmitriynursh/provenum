// Передача через оболочку Tauri: invoke("rpc"), событие core-event, системные окна выбора файлов.
import type { Transport } from "./client";
import type { CoreEvent } from "./types";

export function createTauriTransport(): Transport {
  return {
    name: "tauri",
    async request(method, params) {
      const { invoke } = await import("@tauri-apps/api/core");
      if (method === "__core_restart") return invoke("core_restart");
      return invoke("rpc", { method, params });
    },
    onEvent(cb) {
      let un: (() => void) | null = null;
      let dead = false;
      void import("@tauri-apps/api/event").then(async ({ listen }) => {
        const u = await listen<CoreEvent>("core-event", (e) => cb(e.payload));
        if (dead) u();
        else un = u;
      });
      return () => {
        dead = true;
        un?.();
      };
    },
    async pickFiles(kind, multiple) {
      const { invoke } = await import("@tauri-apps/api/core");
      return (await invoke<string[] | null>("pick_files", { kind, multiple })) ?? [];
    },
    async reveal(path) {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("reveal_path", { path });
    },
    async pickSave(name, extension) {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<string | null>("pick_save", { name, extension });
    },
    async notify(title, body) {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("notify", { title, body });
    },
    onFileDrop(cb, over) {
      let un: (() => void) | null = null;
      let dead = false;
      void import("@tauri-apps/api/event").then(async ({ listen }) => {
        const all = await Promise.all([
          listen<{ paths: string[] }>("tauri://drag-drop", (e) => cb(e.payload.paths ?? [])),
          listen<{ paths?: string[] }>("tauri://drag-enter", (e) => over?.(!!e.payload.paths?.length)),
          listen("tauri://drag-leave", () => over?.(false)),
        ]);
        const u = () => all.forEach((x) => x());
        if (dead) u();
        else un = u;
      });
      return () => {
        dead = true;
        un?.();
      };
    },
    onCloseRequest(ask) {
      let un: (() => void) | null = null;
      let dead = false;
      void Promise.all([import("@tauri-apps/api/event"), import("@tauri-apps/api/core")]).then(async ([{ listen }, { invoke }]) => {
        const u = await listen("close-requested", () => {
          void invoke("close_answer", { answer: "wait" }); // окно живо и думает: оболочка не закрывает сама
          void ask().then((ok) => invoke("close_answer", { answer: ok ? "close" : "stay" }), () => invoke("close_answer", { answer: "stay" }));
        });
        if (dead) u();
        else un = u;
      });
      return () => {
        dead = true;
        un?.();
      };
    },
    async closeNow() {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("close_answer", { answer: "close" });
    },
  };
}

// Мост разработки: окно в обычном браузере говорит с настоящей службой `python -m analyst.service`.
// Только для разработки: слушает 127.0.0.1, пускает только окно с этого же компьютера по случайному ключу сеанса.
// В сборку программы не входит (папка app/dev не подключается к Vite).
//
//   node app/dev/bridge.mjs            печатает адрес окна с ключом
//   npm run dev:real                   окно без поддельного ядра на порту 5173
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { WebSocketServer } from "ws";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const key = randomBytes(16).toString("hex");
const data = process.env.PROVENUM_DEV_DATA ?? join(tmpdir(), "provenum-dev");
mkdirSync(join(data, "secrets"), { recursive: true });
const ORIGINS = new Set(["http://127.0.0.1:5173", "http://localhost:5173"]);

const [cmd, ...args] = process.env.PROVENUM_PYTHON ? [process.env.PROVENUM_PYTHON, "-m", "analyst.service"] : ["uv", "run", "python", "-m", "analyst.service"];
// PROVENUM_DEV_AGENT=app/dev/agent-script.json: служба отвечает записанными ответами вместо модели (те же, что в tests/service/agent_model.py).
// Живых вызовов нет, ключ не нужен. Только для разработки, в сборку не входит.
const agent = process.env.PROVENUM_DEV_AGENT ? resolve(root, process.env.PROVENUM_DEV_AGENT) : null;
const agentEnv = agent ? { PROVENUM_TEST_MODEL_MODULE: "agent_model", PROVENUM_TEST_SCRIPT: agent, PYTHONPATH: [join(root, "tests", "service"), process.env.PYTHONPATH].filter(Boolean).join(process.platform === "win32" ? ";" : ":") } : {};
let client = null;
const broadcast = (obj) => { if (client && client.readyState === 1) client.send(JSON.stringify(obj)); };
let svc;
function startService() {
  const me = spawn(cmd, args, {
    cwd: root,
    stdio: ["pipe", "pipe", "inherit"],
    env: {
      ...process.env, PYTHONUTF8: "1", ...agentEnv,
      // данные разработки лежат отдельно, настоящее хранилище ключей Windows не трогаем
      PROVENUM_APPDATA: join(data, "appdata"), PROVENUM_DOCUMENTS: join(data, "documents"), PROVENUM_TEST_SECRETS: join(data, "secrets", "store.json"),
    },
  });
  svc = me;
  me.on("exit", (code) => { if (me !== svc) return; console.error(`[мост] служба завершилась, код ${code}`); broadcast({ jsonrpc: "2.0", method: "event", params: { type: "core.stopped", reason: `код ${code}` } }); });
  createInterface({ input: me.stdout }).on("line", (line) => { if (client && client.readyState === 1) client.send(line); });
}
startService();

const wss = new WebSocketServer({
  host: "127.0.0.1", port: Number(process.env.PROVENUM_BRIDGE_PORT ?? 0),
  verifyClient: ({ origin, req }) => {
    const k = new URL(req.url ?? "/", "http://x").searchParams.get("key");
    return ORIGINS.has(origin ?? "") && k === key;
  },
});
wss.on("connection", (ws) => {
  client?.close();
  client = ws;
  ws.on("message", (m) => {
    const text = String(m);
    // __core_restart: как оболочка, запускаем службу заново (старая должна быть остановлена или уже остановилась)
    if (/"method"\s*:\s*"__core_restart"/.test(text)) {
      const id = JSON.parse(text).id;
      const old = svc; svc = null;
      try { old?.kill(); } catch { /* уже остановлена */ }
      startService();
      ws.send(JSON.stringify({ jsonrpc: "2.0", id, result: null }));
      return;
    }
    svc.stdin.write(text.replace(/\r?\n/g, " ") + "\n");
  });
});
wss.on("listening", () => {
  const { port } = wss.address();
  console.log(`[мост] служба: ${cmd} ${args.join(" ")}; данные: ${data}${agent ? `; агент на записанных ответах: ${agent}` : ""}`);
  console.log(`[мост] откройте окно: http://127.0.0.1:5173/?bridge=${port}&key=${key}`);
});
for (const s of ["SIGINT", "SIGTERM"]) process.on(s, () => { svc?.kill(); process.exit(0); });

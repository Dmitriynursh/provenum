// Стенд сквозных тестов: свой сервер окна (vite, режим dev:real), свой мост (app/dev/bridge.mjs) с настоящей службой, своя папка данных.
//
// Порт 5173 мост ждёт жёстко (список разрешённых адресов окна в app/dev/bridge.mjs), но он может быть занят чужим сервером разработки.
// Поэтому свой vite стоит на свободном порту, а браузеру запросы к http://127.0.0.1:5173 подменяются на него (см. attachWindow).
import { type ChildProcess, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";

export const APP = resolve(import.meta.dirname, "..");
export const ROOT = resolve(APP, "..");
export const WINDOW_ORIGIN = "http://127.0.0.1:5173";

export async function freePort(): Promise<number> {
  return new Promise((ok, fail) => {
    const s = createServer();
    s.once("error", fail);
    s.listen(0, "127.0.0.1", () => {
      const { port } = s.address() as { port: number };
      s.close(() => ok(port));
    });
  });
}

async function until(check: () => Promise<boolean>, what: string, ms = 60_000): Promise<void> {
  const t0 = Date.now();
  for (;;) {
    if (await check().catch(() => false)) return;
    if (Date.now() - t0 > ms) throw new Error(`не дождались: ${what}`);
    await new Promise((r) => setTimeout(r, 150)); // опрос готовности процесса, не пауза теста
  }
}

export interface Vite { port: number; stop(): void }

/** vite с настройками `npm run dev:real` (без поддельного ядра), только порт свой. */
export async function startVite(): Promise<Vite> {
  const port = await freePort();
  const proc = spawn(process.execPath, [join(APP, "node_modules", "vite", "bin", "vite.js"), "--host", "127.0.0.1", "--port", String(port)], {
    cwd: APP, stdio: ["ignore", "pipe", "pipe"],
  });
  proc.stdout?.resume();
  proc.stderr?.resume();
  await until(async () => (await fetch(`http://127.0.0.1:${port}/`)).ok, "vite");
  return { port, stop: () => proc.kill() };
}

export interface Bridge {
  port: number; key: string; dataDir: string; proc: ChildProcess; log: string[];
  /** Служба (дочерний процесс моста) завершается: окно получает событие core.stopped. */
  killService(): Promise<void>;
  stop(): void;
}

function pythonBin(): string {
  return process.env.PROVENUM_PYTHON ?? join(ROOT, ".venv", "Scripts", "python.exe");
}

/** Мост со службой; `dataDir` — своя папка данных (проекты, настройки, хранилище секретов). */
export async function startBridge(dataDir?: string, env: Record<string, string> = {}): Promise<Bridge> {
  const dir = dataDir ?? mkdtempSync(join(tmpdir(), "provenum-e2e-"));
  const port = await freePort();
  const proc = spawn(process.execPath, [join(APP, "dev", "bridge.mjs")], {
    cwd: APP, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PROVENUM_DEV_DATA: dir, PROVENUM_BRIDGE_PORT: String(port), PROVENUM_PYTHON: pythonBin(), PYTHONUTF8: "1",
      // Собранная копия Python для расчётов по файлам общая для всех на компьютере (папка во временной папке): параллельная сборка другого
      // исполнителя или другого кода её удаляет посреди работы. Своя папка кэша делает тесты независимыми.
      PROVENUM_RUNTIME_CACHE: process.env.PROVENUM_RUNTIME_CACHE ?? join(ROOT, ".local", "e2e", "runtime-cache"), ...env },
  });
  const log: string[] = [];
  let key = "";
  for (const stream of [proc.stdout!, proc.stderr!]) {
    createInterface({ input: stream }).on("line", (l) => {
      log.push(l);
      const m = /[?&]key=([0-9a-f]+)/.exec(l);
      if (m) key = m[1]!;
      if (log.length > 400) log.shift();
    });
  }
  await until(async () => key !== "", "мост");
  return {
    port, key, dataDir: dir, proc, log,
    async killService() {
      // служба — дочерний процесс моста: найдём и остановим только его
      const { execFileSync } = await import("node:child_process");
      const out = execFileSync("powershell", ["-NoProfile", "-Command",
        `Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq ${proc.pid} -and $_.CommandLine -like '*analyst.service*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }`], { encoding: "utf8" });
      if (!out.trim()) throw new Error("служба моста не найдена");
    },
    stop() { proc.kill(); },
  };
}

export function cleanup(dir: string): void {
  try { rmSync(dir, { recursive: true, force: true }); } catch { /* занято службой: временная папка, система уберёт */ }
}

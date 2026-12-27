// Общие приспособления тестов: стенд (vite + мост + служба), окно, ответы на запросы пути, ожидание ответов службы.
import { test as base, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { type Bridge, cleanup, ROOT, startBridge, startVite, type Vite, WINDOW_ORIGIN } from "./stack.ts";

export { expect };

type Frame = { dir: "→" | "←"; text: string; json: any };

export class App {
  frames: Frame[] = [];
  private waiters: Array<{ pred: (f: Frame) => boolean; ok: (f: Frame) => void }> = [];
  /** Ответы на окна выбора файла, папки и места сохранения (в режиме моста это prompt). */
  answers = { file: "" as string, folder: "" as string, save: "" as string };
  constructor(public page: Page, public bridge: Bridge, public vite: Vite, public secrets: string[]) {
    page.on("websocket", (ws) => {
      ws.on("framesent", (f) => this.push({ dir: "→", text: String(f.payload) }));
      ws.on("framereceived", (f) => this.push({ dir: "←", text: String(f.payload) }));
    });
    page.on("dialog", (d) => {
      const m = d.message();
      void d.accept(d.type() !== "prompt" ? undefined : m.startsWith("Folder") ? this.answers.folder : m.startsWith("Save") ? this.answers.save : this.answers.file);
    });
  }
  private push(f: { dir: "→" | "←"; text: string }): void {
    let json: any = null;
    try { json = JSON.parse(f.text); } catch { /* не JSON-RPC */ }
    const fr = { ...f, json };
    this.frames.push(fr);
    this.waiters = this.waiters.filter((w) => { if (w.pred(fr)) { w.ok(fr); return false; } return true; });
  }
  /** Ждёт кадр, который удовлетворяет условию (уже пришедшие тоже считаются). */
  waitFrame(pred: (f: Frame) => boolean, timeout = 60_000): Promise<Frame> {
    const had = this.frames.find(pred);
    if (had) return Promise.resolve(had);
    return new Promise((ok, fail) => {
      const t = setTimeout(() => fail(new Error("не дождались ответа службы")), timeout);
      this.waiters.push({ pred, ok: (f) => { clearTimeout(t); ok(f); } });
    });
  }
  /** Следующий ответ службы на вызов метода после этого момента. */
  async nextResult(method: string, after = this.frames.length, timeout = 60_000): Promise<any> {
    const ids = new Set<number>();
    const sent = await this.waitFrame((f) => f.dir === "→" && f.json?.method === method && this.frames.indexOf(f) >= after, timeout);
    ids.add(sent.json.id);
    const from = this.frames.indexOf(sent); // после повторного открытия окна номера начинаются заново: ответ ищем только после своего запроса
    const got = await this.waitFrame((f) => f.dir === "←" && f.json?.id === sent.json.id && this.frames.indexOf(f) > from, timeout);
    if (got.json.error) throw new Error(`${method}: ${got.json.error.message}`);
    return got.json.result;
  }
  async open(): Promise<void> {
    await this.page.goto(`${WINDOW_ORIGIN}/?bridge=${this.bridge.port}&key=${this.bridge.key}`);
  }
  /** Службу перезапустили: у моста новый ключ, окно открывается заново, данные на диске те же. */
  async reconnect(bridge: Bridge): Promise<void> {
    this.bridge = bridge;
    this.frames = [];
    await this.open();
  }
  get main() { return this.page.getByRole("main"); }
  redact(text: string): string { return this.secrets.reduce((t, s) => (s ? t.split(s).join("***") : t), text); }
}

/** Данные входа на учебный сервер из .local/pg.json основной папки репозитория (только чтение, роль reader). Пароль никуда не печатается. */
export function pgReader(): { host: string; port: number; user: string; password: string } | null {
  const common = execFileSync("git", ["-C", ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"], { encoding: "utf8" }).trim();
  const f = join(resolve(common, ".."), ".local", "pg.json");
  if (!existsSync(f)) return null;
  const j = JSON.parse(readFileSync(f, "utf8"));
  return { host: j.host, port: j.port, user: j.reader.user, password: j.reader.password };
}

/** Записывает значение в поле без попадания в журнал действий (для пароля). */
export async function fillSecret(page: Page, locator: ReturnType<Page["getByLabel"]>, value: string): Promise<void> {
  await locator.evaluate((el, v) => {
    const input = el as HTMLInputElement;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, v);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }, value);
}

export const test = base.extend<{ app: App; dataDir: string; agent: boolean }, { vite: Vite }>({
  agent: [false as boolean | string, { option: true }], // строка — свой файл ответов в app/dev; test.use({ agent: true }): вместо модели записанные ответы, поле вопроса видно, ключ не нужен
  vite: [async ({}, use) => {
    const v = await startVite();
    await use(v);
    v.stop();
  }, { scope: "worker" }],
  // Файлы тестов (исходные данные, выгрузки) лежат во временной папке, вне папки результатов Playwright.
  dataDir: async ({}, use) => {
    const dir = mkdtempSync(join(tmpdir(), "provenum-e2e-files-"));
    await use(dir);
    cleanup(dir);
  },
  app: async ({ context, page, vite, agent }, use, testInfo) => {
    const data = mkdtempSync(join(tmpdir(), "provenum-e2e-"));
    if (agent) { // модель «настроена» без ключа и сети: отвечает записанный сценарий
      mkdirSync(join(data, "appdata"), { recursive: true });
      writeFileSync(join(data, "appdata", "model.json"), JSON.stringify({ provider: "openai_compat", model: "script", baseUrl: "http://127.0.0.1:9/v1", turnLimit: "1", monthLimit: "10", price: { input: "0", cached: "0", output: "0" }, tested: true }));
    }
    const bridge = await startBridge(data, { PROVENUM_TEST_TODAY: "2026-12-27", ...(agent ? { PROVENUM_DEV_AGENT: `app/dev/${typeof agent === "string" ? agent : "agent-script.json"}` } : {}) }) /* «сегодня» постоянное: быстрые периоды не зависят от дня прогона */;
    // 5173 мост ждёт жёстко, а порт может быть занят чужим сервером: запросы окна к нему уходят на свой vite
    await context.route(/^http:\/\/127\.0\.0\.1:5173\//, async (route) => {
      const r = await route.fetch({ url: route.request().url().replace(":5173", `:${vite.port}`) });
      await route.fulfill({ response: r });
    });
    await page.routeWebSocket(/^ws:\/\/127\.0\.0\.1:5173\//, () => { /* горячую перезагрузку чужого сервера не пускаем */ });
    const pg = pgReader();
    const app = new App(page, bridge, vite, pg ? [pg.password] : []);
    await use(app);
    if (testInfo.status !== testInfo.expectedStatus) {
      // обмен окна со службой: только имена методов и параметры вызовов без паролей (source.test, source.connect, source.password пропускаются)
      const calls = app.frames.filter((f) => !/^source\.(test|connect|password)$/.test(f.json?.method ?? "")).map((f) => f.json?.method
        ? `${f.dir} #${f.json.id ?? "-"} ${f.json.method} ${f.json.method === "event" ? f.json.params?.type : JSON.stringify(f.json.params ?? {}).slice(0, 800)}`
        : `${f.dir} #${f.json?.id} ${f.json?.error ? "ОШИБКА " + JSON.stringify(f.json.error).slice(0, 200) : "ответ"}`);
      writeFileSync(testInfo.outputPath("window-calls.txt"), app.redact(calls.join("\n")));
      writeFileSync(testInfo.outputPath("service-log.txt"), app.redact(app.bridge.log.join("\n")));
    }
    app.bridge.stop();
    cleanup(app.bridge.dataDir);
  },
});

/** Независимый запрос к учебной базе (python + asyncpg, роль reader). Параметры $1, $2 … передаются строками, даты как «2025-01-01». */
export function pgExpected(database: string, sql: string, ...args: string[]): string[][] {
  const pg = pgReader()!;
  const py = join(ROOT, ".venv", "Scripts", "python.exe");
  const out = execFileSync(py, [join(import.meta.dirname, "pg_query.py"), database, sql, ...args], {
    encoding: "utf8",
    env: { ...process.env, E2E_PGHOST: pg.host, E2E_PGPORT: String(pg.port), E2E_PGUSER: pg.user, E2E_PGPASSWORD: pg.password, PYTHONUTF8: "1" },
  });
  return JSON.parse(out);
}

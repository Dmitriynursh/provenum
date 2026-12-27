import { type TileReq, saveTile } from "./tile";
// Поддельное ядро: выполняет весь договор в памяти на трёх проектах макета. Только для разработки и тестов.
import type { Transport } from "../client";
import type {
  Analysis, AppInfo, BuildPlan, Cell, ColumnType, CoreEvent, DashFilter, Dashboard, FilterTarget, Live, Fact, FileInspect, HumanQuestion, LearnState, Method, Methods, ModelStatus, Param, ResultPage, RpcError, Settings, Source, Step, TableInfo, TestReport,
} from "../types";
import { type CatTable, DEMOS, bigCatalog, catalogOf, fx, pct, sum } from "./data";
import { buildDashboard, buildOptionsFor, checkAttach, grantSql, listTables, srcFor, tableRows } from "./tables";
import {
  type PState, type Res, applyDate, buildProject, clone, demoById, err, execStep, makePassport, mkStep, now, project, questionOpen, refreshStep, restore, rn, snapshot, syncAnalysis,
} from "./engine";
import { Agent } from "./agent";
import { DashAgent } from "./dashChat";
import * as ED from "./editor";

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const lat = (min = 60, max = 320) => sleep(min + Math.random() * (max - min));
const fail = (e: RpcError): never => { throw e; };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Handler = (p: any) => unknown | Promise<unknown>;

export function createFakeTransport(): Transport {
  const subs = new Set<(e: CoreEvent) => void>();
  const emit = (e: CoreEvent) => queueMicrotask(() => subs.forEach((s) => s(e)));
  const core = new FakeCore(emit);
  return {
    name: "fake",
    async request(method, params) {
      await lat();
      return clone(await core.handle(method as Method, params as never));
    },
    onEvent(cb) { subs.add(cb); return () => subs.delete(cb); },
    async pickFiles(kind) {
      if (kind === "folder") return ["C:\\Users\\Me\\Documents\\Provenum"];
      return [(globalThis as { __pick?: string }).__pick ?? "C:\\Data\\Заявки 2026.xlsx"]; // __pick: проверка вручную другого файла
    },
    async pickSave(name, extension) { return `C:\\Users\\Me\\Documents\\${name}.${extension}`; },
    onFileDrop() { return () => {}; },
  };
}

export class FakeCore {
  settings: Settings = { language: typeof navigator !== "undefined" && navigator.language.startsWith("ru") ? "ru" : "en", theme: "system" };
  model: ModelStatus = { configured: false, provider: null, model: null, baseUrl: null, hasKey: false, tested: false, missing: ["provider", "key"], turnLimit: "0.50", monthLimit: "10.00", monthSpent: "0.10", price: null };
  projects = new Map<string, PState>();
  forgotten = new Set<string>();
  ops = new Map<string, unknown>();
  jobs = new Map<string, { cancelled: boolean }>();
  scans = new Map<string, string>();
  /** Изучение таблиц: проект|источник → таблица → состояние. Источника здесь нет — все его таблицы изучены (учебные проекты). */
  lz = new Map<string, Map<string, { state: LearnState; at?: string; skipped?: string[] }>>();
  /** Какие таблицы выбраны при подключении: проект|источник → имена. Нет записи — все. */
  chosen = new Map<string, Set<string>>();
  /** Для проверки: эти таблицы изучаются не полностью (как при сорванном шаге). */
  failTables = new Set<string>();
  agent: Agent;
  dashAgent: DashAgent;
  diag: string[] = [];
  seq = 0;
  firstJob = "";
  constructor(public emit: (e: CoreEvent) => void) {
    DEMOS.forEach((d, i) => {
      const ps = buildProject(d, `C:\\Users\\Me\\Documents\\Provenum\\${d.name}`);
      ps.card.openedAt = new Date(Date.now() - [0, 86400000, 6 * 86400000][i]!).toISOString();
      this.projects.set(ps.path, ps);
    });
    this.agent = new Agent(this);
    this.dashAgent = new DashAgent(this);
    // проверка скорости: ?fakebig в адресе добавляет к проекту «Оптовые продажи» источник на 3000 таблиц
    if (typeof location !== "undefined" && /fakebig/.test(location.search)) this.addBig([...this.projects.values()][0]!);
    // ?editor — в первый проект добавлены анализ и дашборд «Продажи: редактор» (договор 0.4.0)
    if (typeof location !== "undefined" && /[?&]editor/.test(location.search)) ED.seedEditor([...this.projects.values()][0]!);
    // ?model — модель уже подключена: для снимков и ручной проверки без настройки ключа
    if (typeof location !== "undefined" && /[?&]model/.test(location.search)) this.model = { ...this.model, configured: true, provider: "anthropic", model: "model-x", hasKey: true, tested: true, missing: [] };
    (globalThis as { __fakeCore?: FakeCore }).__fakeCore = this;
  }
  diagText(): string {
    const lines = [
      '{"t":"2026-12-27T09:00:00Z","v":"0.5.0-fake","event":"start","startMs":1840,"state":"ok"}',
      '{"t":"2026-12-27T09:01:12Z","cmd":"source.tables","ms":212,"queries":2,"queryMs":180,"tables":5}',
      '{"t":"2026-12-27T09:02:40Z","cmd":"table.list","ms":96,"queries":1,"queryMs":60,"tables":3000}',
      '{"t":"2026-12-27T09:05:03Z","cmd":"table.rows","ms":41,"code":"no_access","class":"PgPrivilege","where":"core.tables"}',
      ...this.diag.map((x) => JSON.stringify({ t: new Date().toISOString(), client: x })),
    ];
    return `Отчёт о работе программы\nВерсия 0.5.0-fake\n\n${lines.join("\n")}`;
  }
  addBig(ps: PState): Source {
    const s: Source & { demo?: string } = { id: "sbig", name: "Большое хранилище", kind: "postgres", status: "ready", statusText: "Только чтение", level: 2, tables: 3000, hidden: [], dataUntil: "2026-11-30", limits: { seconds: 60, rows: 1_000_000 }, readOnly: "yes", warnings: [], favorites: [], access: { readable: bigCatalog().filter((x) => x.access).length, total: 3000 }, pg: { host: "big.local", port: 5432, database: "big", user: "analyst_ro", ssl: "prefer" }, demo: "big" };
    ps.sources.push(s);
    this.lz.set(this.lzKey(ps.path, s.id), new Map(bigCatalog().map((tb) => [tb.name, { state: "no" as LearnState }])));
    return s;
  }
  ps(path: string): PState {
    const p = this.projects.get(path);
    if (!p) return fail(err("project_missing", "Проект не найден", { hint: "Возможно, папку переместили." }));
    return p;
  }
  info(): AppInfo { return { version: "0.5.0-fake", settings: this.settings, projects: [...this.projects.values()].filter((p) => !this.forgotten.has(p.path)).map((p) => p.card), model: this.model }; }
  nextJob() { const id = `job-${++this.seq}`; this.jobs.set(id, { cancelled: false }); return id; }

  async handle(method: Method, p: { opId?: string }): Promise<unknown> {
    const opId = p.opId;
    if (opId && this.ops.has(opId)) return this.ops.get(opId);
    const h = (this.table as Record<string, Handler>)[method];
    if (!h) return fail(err("bad_request", `Неизвестная команда ${method}`));
    const r = await h.call(this, p);
    if (opId) this.ops.set(opId, r);
    return r;
  }

  mutate(ps: PState, fn: () => void): void { snapshot(ps); fn(); this.emit({ type: "project.changed", project: ps.path }); }
  analysis(ps: PState, id: string): Analysis { return ps.analyses.find((a) => a.id === id) ?? fail(err("not_found", "Анализа нет")); }
  stepOf(a: Analysis, id: string): Step { return a.steps.find((s) => s.id === id) ?? fail(err("not_found", "Шага нет")); }

  lzKey(project: string, source: string): string { return `${project}|${source}`; }
  /** Таблицы источника по названиям. */
  tablesOf(ps: PState, src: Source): CatTable[] {
    const dm = (src as Source & { demo?: string }).demo ?? ps.demo.id;
    // дополнительный файл учебного проекта: одна таблица — лист файла
    if (src.kind === "file" && !(src as Source & { demo?: string }).demo && src.file && ps.demo.kind !== "files") {
      return [{ name: `${src.name}, ${src.file.sheet ?? "Лист1"}`, rows: src.file.rows, comment: "План по месяцам", access: true, cols: [["Месяц", "date"], ["Филиал", "text"], ["План", "decimal"]] }];
    }
    return dm === "big" ? bigCatalog() : catalogOf(demoById(dm));
  }
  /** Таблицы источника, которые читает запрос и которые ещё не изучены. */
  unlearnedIn(ps: PState, sourceId: string | undefined, sql: string): { src: Source; name: string }[] {
    const src = ps.sources.find((x) => x.id === sourceId);
    const map = src ? this.lz.get(this.lzKey(ps.path, src.id)) : undefined;
    if (!src || !map) return [];
    return this.tablesOf(ps, src).filter((tb) => map.get(tb.name)?.state === "no" && new RegExp(`(^|[^\\w])${(tb.name.split(".").pop() ?? tb.name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}([^\\w]|$)`, "i").test(sql)).map((tb) => ({ src, name: tb.name }));
  }
  /** Изучить таблицу: ставит состояние, добавляет знание о таблице, сообщает окну. Не изучилось полностью — partial и причины. */
  markLearned(ps: PState, src: Source, name: string): void {
    const map = this.lz.get(this.lzKey(ps.path, src.id));
    if (!map) return;
    const tb = this.tablesOf(ps, src).find((x) => x.name === name);
    const bad = this.failTables.has(name);
    map.set(name, bad ? { state: "partial", at: now(), skipped: ["Связи с другими таблицами не проверены: запрос не уложился в предел времени"] } : { state: "yes", at: now() });
    if (!src.dataUntil) src.dataUntil = "2026-11-30";
    ps.facts = ps.facts.filter((f) => !(f.id === `f-tb-${src.id}-${name}`));
    ps.facts.push({ id: `f-tb-${src.id}-${name}`, source: src.id, table: name, kind: "table", text: `Таблица «${name}»: ${tb?.rows != null ? `${tb.rows.toLocaleString("ru-RU")} строк` : "строки"}`, status: "assumed", basis: "По данным", affectsNumbers: false });
    this.emit({ type: "knowledge.changed", project: ps.path, source: src.id });
  }
  /** Первое использование таблиц запросом: по каждой неизученной таблице идёт «Первый раз читаю таблицу …» и она изучается. */
  async learnFor(ps: PState, sourceId: string | undefined, sql: string, jobId: string, job: { cancelled: boolean }): Promise<boolean> {
    const list = this.unlearnedIn(ps, sourceId, sql);
    for (const { src, name } of list) {
      if (job.cancelled) return false;
      this.emit({ type: "job.progress", job: jobId, done: 0, total: null, text: `Первый раз читаю таблицу ${name}…` });
      await sleep(450);
      this.markLearned(ps, src, name);
    }
    return true;
  }

  /** Выполнить шаг как задание: ход, отмена, события. Возвращает номер задания. */
  runStep(ps: PState, a: Analysis, s: Step, selection?: string): string {
    const jobId = this.nextJob();
    const job = this.jobs.get(jobId)!;
    void (async () => {
      if (!(await this.learnFor(ps, s.source, s.sql ?? "", jobId, job))) {
        this.emit({ type: "job.done", job: jobId, error: err("canceled", "Запрос остановлен") });
        return;
      }
      const long = /pg_sleep|долго/i.test(s.sql ?? "");
      const steps = long ? 12 : 3;
      for (let i = 1; i <= steps; i++) {
        await sleep(long ? 500 : 140);
        if (job.cancelled) {
          this.emit({ type: "job.done", job: jobId, error: err("canceled", "Запрос остановлен") });
          return;
        }
        this.emit({ type: "job.progress", job: jobId, done: i, total: steps, text: "Выполняю запрос" });
      }
      const probe = selection ? { ...s, sql: selection } : s;
      const r = execStep(ps, probe);
      if ("code" in r) { s.error = r; s.result = null; s.state = "blocked"; s.findings = []; }
      else { s.error = undefined; s.result = r.info; s.stale = false; refreshStep(ps, s); }
      const idx = a.steps.indexOf(s);
      a.steps.slice(idx + 1).forEach((x) => { if ((x.kind === "sql" && x.result) || x.kind === "text") x.stale = true; });
      syncAnalysis(a);
      this.emit({ type: "step.changed", project: ps.path, analysis: a.id, step: clone(s) });
      this.emit({ type: "project.changed", project: ps.path });
      this.emit({ type: "job.done", job: jobId, ...("code" in r ? { error: r } : {}) });
    })();
    return jobId;
  }

  table = {
    "app.info": () => this.info(),
    "app.settings": (p: Partial<Settings>) => { this.settings = { ...this.settings, ...p, ...{} }; delete (this.settings as unknown as Record<string, unknown>).opId; return this.settings; },
    "project.create": (p: { name: string; parent?: string; timezone: string }) => {
      const ps = buildProject(DEMOS[0]!, `${p.parent ?? "C:\\Users\\Me\\Documents\\Provenum"}\\${p.name}`, { name: p.name });
      Object.assign(ps, { sources: [], analyses: [], dashboards: [], facts: [], questions: [], journal: [] });
      ps.card.kind = "empty";
      ps.timezone = p.timezone;
      this.projects.set(ps.path, ps);
      return project(ps);
    },
    "project.open": (p: { path: string }) => { const ps = this.ps(p.path); ps.card.openedAt = now(); return project(ps); },
    "project.demo": () => {
      const path = "C:\\Users\\Me\\Documents\\Provenum\\Учебный проект";
      if (!this.projects.has(path)) this.projects.set(path, buildProject(DEMOS[0]!, path, { name: "Учебный проект", demo: true }));
      this.forgotten.delete(path);
      const ps = this.projects.get(path)! as PState & { notice?: string | null; prepared?: boolean };
      // как служба: проект открывается сразу, данные догружает задание; повтор догружает недостающее, готовому проекту задания не нужно
      if (ps.prepared && !ps.notice) return { ...project(ps), job: null };
      const job = this.nextJob();
      const L = ["Готовлю место для расчётов", "Загружаю таблицы", "Проверяю данные"];
      void (async () => {
        for (let i = 0; i < L.length; i++) { this.emit({ type: "job.progress", job, done: i, total: L.length, text: L[i]! }); await sleep(600); }
        if ((globalThis as { __demoFail?: boolean }).__demoFail) ps.notice = "Учебные данные не загрузились. Нажмите «Повторить загрузку» ещё раз.";
        else { ps.notice = null; ps.prepared = true; }
        this.emit({ type: "project.changed", project: ps.path });
        this.emit({ type: "job.done", job });
      })();
      return { ...project(ps), job };
    },
    "project.get": (p: { project: string }) => project(this.ps(p.project)),
    "project.rename": (p: { project: string; name: string }) => { const ps = this.ps(p.project); ps.card.name = p.name; return project(ps); },
    "project.timezone": (p: { project: string; timezone: string }) => {
      const ps = this.ps(p.project);
      if (!/^[A-Za-z_]+\/[A-Za-z_+\-0-9/]+$|^UTC$/.test(p.timezone)) fail(err("bad_request", "Неизвестный часовой пояс"));
      this.mutate(ps, () => { ps.timezone = p.timezone; ps.analyses.forEach((a) => { a.steps.forEach((s) => { if (s.result || s.kind === "text") s.stale = true; }); syncAnalysis(a); }); });
      return project(ps);
    },
    "project.trust": (p: { project: string }) => { const ps = this.ps(p.project); ps.trusted = true; return project(ps); },
    "project.forget": (p: { path: string }) => { this.forgotten.add(p.path); return this.info(); },

    "source.test": async (p: { pg: NonNullable<Source["pg"]>; password: string }): Promise<TestReport> => {
      const base: TestReport = { ok: false, readOnly: "unknown", warnings: [], extensions: [], tables: [] };
      const { host, database, ssl, user } = p.pg;
      await sleep(500);
      if (/^bad|нет/.test(host)) return { ...base, error: err("pg_network", "Сервер не отвечает по этому адресу", { hint: "Проверьте адрес и порт." }) };
      if (/cloud/.test(host) && ssl === "disable") return { ...base, error: err("pg_ssl", "Сервер требует защищённое соединение") };
      if (p.password === "wrong" || !p.password) return { ...base, error: err("pg_auth", "Сервер не принял имя или пароль") };
      if (database === "nodb") return { ...base, error: err("pg_other", "Такой базы на сервере нет") };
      if (host === "slow") { await sleep(1500); return { ...base, error: err("pg_timeout", "Сервер не ответил за 10 секунд") }; }
      const d = demoById(/clinic|клиник/i.test(database) ? "clinic" : "sales");
      const rw = /^(admin|postgres)$/.test(user);
      return {
        ok: true, server: "PostgreSQL 16.4", readOnly: rw ? "no" : "yes",
        warnings: rw ? ["У этой роли есть право менять данные. Программа ничего не меняет, но безопаснее подключиться ролью только для чтения."] : [],
        safeRoleSql: rw ? `CREATE ROLE provenum_ro LOGIN PASSWORD '...';\nGRANT CONNECT ON DATABASE ${database} TO provenum_ro;\nGRANT USAGE ON SCHEMA public TO provenum_ro;\nGRANT SELECT ON ALL TABLES IN SCHEMA public TO provenum_ro;` : undefined,
        extensions: /ext/.test(host) || rw ? [{ name: "pg_trgm", trusted: true }, { name: "plpython3u", trusted: false }] : [],
        tables: (database === "big" ? bigCatalog() : catalogOf(d)).map((t) => ({ name: t.name, rows: t.rows, comment: t.comment, access: t.access })),
      };
    },
    "source.connect": (p: { project: string; name: string; pg: NonNullable<Source["pg"]>; tables: string[] }) => {
      const ps = this.ps(p.project);
      const big = p.pg.database === "big";
      const d = demoById(/clinic|клиник/i.test(p.pg.database) ? "clinic" : "sales");
      const cat = big ? bigCatalog() : catalogOf(d);
      const s: Source & { demo?: string } = { id: `s${ps.sources.length + 1}-${++this.seq}`, name: p.name, kind: "postgres", status: "ready", statusText: "Только чтение", level: 2, tables: p.tables.length, hidden: [], dataUntil: null, limits: { seconds: 60, rows: 1_000_000 }, readOnly: "yes", warnings: [], favorites: [], access: { readable: cat.filter((x) => x.access).length, total: cat.length }, pg: p.pg, demo: big ? "big" : d.id };
      ps.sources.push(s);
      // как служба: подключили — прочитаны только названия; ни одна таблица не изучена
      this.lz.set(this.lzKey(ps.path, s.id), new Map(cat.map((tb) => [tb.name, { state: "no" as LearnState }])));
      this.chosen.set(this.lzKey(ps.path, s.id), new Set(p.tables));
      ps.card.kind = ps.sources.some((x) => x.kind === "file") ? "mixed" : "database";
      this.emit({ type: "project.changed", project: ps.path });
      return s;
    },
    "source.password": (p: { project: string; source: string; user?: string }) => { const s = this.ps(p.project).sources.find((x) => x.id === p.source) ?? fail(err("not_found", "Источника нет")); if (p.user && s.pg) s.pg = { ...s.pg, user: p.user }; s.status = "ready"; s.statusText = "Только чтение"; return s; },
    "source.update": (p: { project: string; source: string; name?: string; level?: 1 | 2 | 3; hidden?: string[]; favorites?: string[]; limits?: Source["limits"] }) => {
      const ps = this.ps(p.project); const s = ps.sources.find((x) => x.id === p.source) ?? fail(err("not_found", "Источника нет"));
      this.mutate(ps, () => { if (p.favorites) s.favorites = p.favorites; if (p.name) s.name = p.name; if (p.level) s.level = p.level; if (p.hidden) s.hidden = p.hidden; if (p.limits) s.limits = p.limits; });
      return s;
    },
    "source.remove": (p: { project: string; source: string }) => { const ps = this.ps(p.project); this.mutate(ps, () => { ps.sources = ps.sources.filter((x) => x.id !== p.source); }); return project(ps); },
    "source.tables": (p: { project: string; source?: string; search?: string }): TableInfo[] => {
      const ps = this.ps(p.project);
      const s = (ps.sources.find((x) => x.id === p.source) ?? ps.sources[0]) as (Source & { demo?: string }) | undefined;
      const d = demoById(s?.demo ?? ps.demo.id);
      const cat = s ? this.tablesOf(ps, s) : catalogOf(d);
      const q = (p.search ?? "").toLowerCase();
      const key = this.lzKey(p.project, s?.id ?? "");
      const lz = this.lz.get(key);
      const chosen = this.chosen.get(key);
      // как служба: тип колонки — один из типов окна, а название из базы отдельным полем (только у базы)
      const pgName: Record<ColumnType, string> = { text: "character varying(50)", integer: "bigint", decimal: "numeric(12,2)", float: "double precision", date: "date", datetime: "timestamp without time zone", boolean: "boolean", other: "uuid" };
      return cat.filter((t) => !q || t.name.toLowerCase().includes(q)).map((t) => {
        const st = lz?.get(t.name) ?? { state: "yes" as LearnState, at: "2026-12-20T09:00:00Z" };
        return {
          access: t.access, name: t.name, source: s?.id ?? "", rows: t.rows, selected: chosen ? chosen.has(t.name) : true, comment: t.comment,
          learned: st.state, ...(st.at ? { learnedAt: st.at } : {}), ...(st.skipped ? { skipped: st.skipped } : {}),
          columns: t.cols.map(([name, type]) => ({ name, type: type as ColumnType, ...(s?.kind === "postgres" ? { typeName: pgName[type as ColumnType] } : {}), unit: /amount|сумма|остаток/.test(name) ? d.unit : null, hidden: (s?.hidden ?? []).includes(`${t.name}.${name}`), note: /phone|full_name|Телефон/.test(name) ? "Личные данные" : "", ...(s?.kind === "file" ? { sample: type === "date" ? "10.05.2026" : type === "integer" ? "36" : type === "decimal" ? "72,5" : "Пример" } : {}) })),
        };
      });
    },
    "file.inspect": (p: { path: string; sheet?: string; headerRow?: number; encoding?: string; delimiter?: string; decimal?: "," | "."; answers?: Record<string, string> }): FileInspect => fileInspect(p),
    "file.import": (p: { project: string; path: string; name: string; sheet: string | null; answers: Record<string, string> }) => {
      const ps = this.ps(p.project);
      // как служба: без ответа на обязательный вопрос чтение отказывает, id вопроса в detail
      if (/^(даты|итого)/i.test(p.name)) {
        // как служба: без ответа на обязательный вопрос чтение отказывает
        for (const id of ["date_order", "totals"]) if (/даты/i.test(p.name) === (id === "date_order") && !p.answers?.[id]) throw { ...err("needs_answer", "Нужен ответ на вопрос о файле", {}), detail: id };
      } else if (/город/i.test(p.name)) {
        if (!p.answers?.layout) throw { ...err("needs_answer", "Нужен ответ на вопрос о файле", {}), detail: "layout" };
        // отпечаток вида, а не имена колонок: переименованная человеком колонка не даёт ложного отказа
        const want = fileInspect({ path: p.path, answers: p.answers }).view;
        if ((p as unknown as { view?: string }).view !== want) throw err("conflict", "Колонки не соответствуют ответам", { hint: "Файл осмотрен заново." });
      } else if (!/Справочник/.test(p.sheet ?? "")) for (const id of ["dates", "amounts", "bad_rows", "totals"]) if (!p.answers?.[id]) throw { ...err("needs_answer", "Нужен ответ на вопрос о файле: без него число может измениться", { hint: "Ответьте на отмеченный вопрос" }), detail: id };
      const s: Source & { demo?: string } = { id: `s${ps.sources.length + 1}-${++this.seq}`, name: p.name, kind: "file", status: "ready", statusText: "Файл на этом компьютере", level: 2, tables: 1, hidden: [], dataUntil: null, limits: { seconds: 60, rows: 1_000_000 }, readOnly: "yes", warnings: [], favorites: [], file: { path: p.path, sheet: p.sheet ?? undefined, rows: 31480 }, demo: "ads" };
      ps.sources.push(s);
      this.lz.set(this.lzKey(ps.path, s.id), new Map(demoById("ads").tables.map((tb) => [tb.name, { state: "no" as LearnState }])));
      ps.card.kind = ps.sources.some((x) => x.kind === "postgres") ? "mixed" : "files";
      this.emit({ type: "project.changed", project: ps.path });
      return s;
    },
    "file.replace": (p: { project: string; source: string; acceptChanges?: boolean }) => {
      const s = this.ps(p.project).sources.find((x) => x.id === p.source) ?? fail(err("not_found", "Источника нет"));
      return { source: s, differences: ["Появилась колонка «Менеджер»", "Строк стало на 214 больше", "Колонка «Сумма» теперь записана текстом"] };
    },
    // как служба: изучает по просьбе человека указанные таблицы, без tables — заново уже изученные; изучать нечего — задание сразу завершается
    "knowledge.scan": (p: { project: string; source: string; tables?: string[] }) => {
      const ps = this.ps(p.project);
      const src = ps.sources.find((x) => x.id === p.source) ?? fail(err("not_found", "Источника нет"));
      const key = this.lzKey(p.project, p.source);
      const running = this.scans.get(key);
      if (running && !this.jobs.get(running)!.cancelled) return { job: running };
      const map = this.lz.get(key);
      const names = p.tables ?? (map ? [...map].filter(([, v]) => v.state !== "no").map(([k]) => k) : this.tablesOf(ps, src).filter((x) => x.access).map((x) => x.name));
      for (const n of names) {
        const tb = this.tablesOf(ps, src).find((x) => x.name === n);
        if (!tb) fail(err("not_found", `Таблицы «${n}» нет`));
        else if (!tb.access) fail(err("no_access", `У роли нет права читать таблицу «${n}»`, { hint: "Нужно право на чтение." }));
      }
      const jobId = this.nextJob(); const job = this.jobs.get(jobId)!;
      if (names.length === 0) { setTimeout(() => this.emit({ type: "job.done", job: jobId }), 20); return { job: jobId }; }
      this.scans.set(key, jobId);
      void (async () => {
        for (let i = 0; i < names.length; i++) {
          if (job.cancelled) { this.scans.delete(key); return this.emit({ type: "job.done", job: jobId, error: err("canceled", "Остановлено") }); }
          this.emit({ type: "job.progress", job: jobId, done: i, total: names.length, text: `Изучаю таблицу ${names[i]}` });
          await sleep(500);
          if (!map) this.lz.set(key, new Map());
          this.lz.get(key)!.set(names[i]!, { state: "no" });
          this.markLearned(ps, src, names[i]!);
        }
        this.emit({ type: "project.changed", project: ps.path });
        this.scans.delete(key);
        this.emit({ type: "job.done", job: jobId });
      })();
      return { job: jobId };
    },
    // как служба: изучает только ещё не изученные таблицы, названные в запросе
    "knowledge.prepare": (p: { project: string; source: string; sql: string }) => {
      const ps = this.ps(p.project);
      const src = ps.sources.find((x) => x.id === p.source);
      const map = src && this.lz.get(this.lzKey(p.project, p.source));
      const jobId = this.nextJob();
      const names = src && map ? this.tablesOf(ps, src).map((x) => x.name).filter((n) => map.get(n)?.state === "no" && p.sql.includes(n)) : [];
      void (async () => {
        for (const n of names) {
          this.emit({ type: "job.progress", job: jobId, done: 0, total: null, text: `Первый раз читаю таблицу ${n}: ключи, даты, связи` });
          await sleep(500);
          this.markLearned(ps, src!, n);
        }
        await sleep(20);
        this.emit({ type: "job.done", job: jobId });
      })();
      return { job: jobId };
    },
    "knowledge.list": (p: { project: string; search?: string }) => {
      const ps = this.ps(p.project); const q = (p.search ?? "").toLowerCase();
      const dateOpt = (i: number) => { const nm = ps.demo.dateNames[i]!; return `${nm[0]!.toUpperCase()}${nm.slice(1)} определяет месяц`; };
      const questions: HumanQuestion[] = ps.questions.map((x) => {
        const rec = ps.qa?.[x.id];
        const open = questionOpen(ps, x.id);
        const picked = x.id === "q-date" ? (ps.dateChoice == null ? null : String(ps.dateChoice)) : ps.unitAnswered ? "yes" : null;
        const optId = rec ? rec.option : picked;
        const label = x.options.find((o) => o.id === optId)?.label ?? "";
        return {
          ...x,
          options: [...x.options.map((o) => ({ ...o })), { id: "other", label: "Другое", freeText: true }],
          answer: open ? null : { option: optId ?? "other", label: rec?.option === "other" ? "Другое" : label, note: rec?.other, at: rec?.at ?? now(), changed: rec ? rec.changed : [x.id === "q-date" ? dateOpt(Number(picked)) : "Единицы подтверждены"] },
          previous: open ? ps.qprev?.[x.id]?.label ?? null : null,
        };
      });
      return { facts: ps.facts.filter((f) => !q || f.text.toLowerCase().includes(q)), questions };
    },
    // что изменит ответ: для вопроса о дате — итог «ноябрь к октябрю» при каждой дате; про остальное честно нет расчёта
    "knowledge.effect": (p: { project: string; question: string }) => {
      const ps = this.ps(p.project);
      if (p.question !== "q-date") return { effect: null };
      const d = ps.demo;
      return {
        effect: {
          measure: `${d.metric} в ноябре ${d.by}`,
          options: [0, 1].map((k) => { const D = d.D[k]!, o = sum(D.o), n = sum(D.n); return { id: String(k), points: d.A.map((a, i) => ({ label: a, value: fx(D.n[i]!, d.dec) })), total: `${Number(pct(n, o)) > 0 ? "+" : ""}${rn(pct(n, o))} %` }; }),
        },
      };
    },
    // настоящего текста у поддельной службы нет: собираем по тем же правилам, что описаны в уровнях
    "source.preview": (p: { project: string; source: string; level: 1 | 2 | 3; hidden?: string[] }) => {
      const ps = this.ps(p.project);
      const s = ps.sources.find((x) => x.id === p.source) ?? fail(err("not_found", "Источника нет"));
      const d = demoById((s as Source & { demo?: string }).demo ?? ps.demo.id);
      const hidden = p.hidden ?? s.hidden;
      const tb = d.tables[0]!;
      const cols = tb.cols.map((c) => c[0]).filter((c) => !hidden.includes(`${tb.name}.${c}`));
      const schema = `${tb.name}: ${cols.join(", ")}${hidden.length ? `\n${hidden.map((h) => h.split(".").pop()).join(", ")}  скрыта` : ""}`;
      if (p.level === 1) return { schema, result: null };
      const D = d.D[ps.dateChoice ?? 0]!;
      const rows = d.A.slice(0, 3).map((a, i) => `${a.padEnd(14)}${fx(D.n[i]!, d.dec).padStart(10)}`);
      return { schema, result: `${d.dim.toLowerCase().padEnd(14)}${d.metric.toLowerCase().padStart(10)}\n${rows.join("\n")}\nещё ${d.A.length - 3} строки` };
    },
    "knowledge.answer": (p: { project: string; question: string; option: string; note?: string }) => {
      const ps = this.ps(p.project);
      ps.questions.find((x) => x.id === p.question) ?? fail(err("not_found", "Вопроса нет"));
      ps.qa ??= {}; ps.qprev ??= {};
      let affected = 0;
      this.mutate(ps, () => {
        if (p.option === "other") {
          ps.qa![p.question] = { option: "other", other: p.note ?? "", at: now(), changed: ["Агент прочтёт ваш ответ; на проверки и числа он не влияет"], affected: 0 };
          return;
        }
        const touched = new Set<string>();
        let effect = "";
        if (p.question === "q-date") {
          applyDate(ps, Number(p.option) as 0 | 1);
          const f = ps.facts.find((x) => x.id === "f-date");
          const nm = ps.demo.dateNames[Number(p.option)]!;
          effect = `${nm[0]!.toUpperCase()}${nm.slice(1)} определяет месяц`;
          if (f) { f.status = "confirmed"; f.text = effect; f.basis = "Вы подтвердили сегодня"; }
          ["a", "b"].forEach((id) => touched.add(id));
        } else {
          ps.unitAnswered = true; effect = p.option === "yes" ? "Единицы подтверждены" : "Единицы в таблице помечены как неподтверждённые";
          const f = ps.facts.find((x) => x.id === "f-unit"); if (f) { f.status = "confirmed"; f.basis = "Вы подтвердили сегодня"; }
        }
        // ядро помечает затронутое устаревшим и ничего не пересчитывает: так же ведёт себя поддельное
        for (const a of ps.analyses) for (const s of a.steps) if (s.result && (touched.size === 0 || touched.has(s.id))) { s.stale = true; s.staleReason = "knowledge"; affected++; }
        for (const d of ps.dashboards) affected += d.tiles.filter((x) => ps.analyses.some((a) => a.id === x.analysisId && a.steps.some((s) => s.id === x.stepId && s.stale))).length;
        ps.qa![p.question] = { option: p.option, at: now(), changed: [effect], affected };
        delete ps.qprev![p.question];
      });
      this.emit({ type: "knowledge.changed", project: ps.path, source: "s1" });
      return { ...project(ps), affected };
    },
    "knowledge.unanswer": (p: { project: string; question: string }) => {
      const ps = this.ps(p.project);
      const x = ps.questions.find((q) => q.id === p.question) ?? fail(err("not_found", "Вопроса нет"));
      ps.qa ??= {}; ps.qprev ??= {};
      let affected = 0;
      this.mutate(ps, () => {
        const was = ps.qa![p.question];
        const picked = p.question === "q-date" ? (ps.dateChoice == null ? null : String(ps.dateChoice)) : ps.unitAnswered ? "yes" : null;
        const label = was ? (was.option === "other" ? (was.other ?? "") : x.options.find((o) => o.id === was.option)?.label ?? "") : x.options.find((o) => o.id === picked)?.label ?? "";
        if (label) ps.qprev![p.question] = { label, at: now() };
        delete ps.qa![p.question];
        if (was?.option === "other") return;
        if (p.question === "q-date") { ps.dateChoice = null; const f = ps.facts.find((y) => y.id === "f-date"); if (f) { f.status = "assumed"; f.basis = "По данным"; } }
        else { ps.unitAnswered = false; const f = ps.facts.find((y) => y.id === "f-unit"); if (f) { f.status = "assumed"; f.basis = "По данным"; } }
        for (const a of ps.analyses) for (const s of a.steps) if (s.result) { s.stale = true; s.staleReason = "knowledge"; affected++; }
      });
      this.emit({ type: "knowledge.changed", project: ps.path, source: "s1" });
      return { ...project(ps), affected };
    },
    "knowledge.resolve": (p: { project: string; fact: string; action: "confirm" | "reject" | "edit"; text?: string }): Fact => {
      const ps = this.ps(p.project); const f = ps.facts.find((x) => x.id === p.fact) ?? fail(err("not_found", "Факта нет"));
      f.status = p.action === "reject" ? "rejected" : "confirmed"; if (p.text) f.text = p.text; f.basis = "Вы подтвердили сегодня";
      this.emit({ type: "knowledge.changed", project: ps.path, source: f.source }); return f;
    },
    "knowledge.note": (p: { project: string; id?: string; text: string; source?: string; table?: string; column?: string }): Fact => {
      const ps = this.ps(p.project);
      let f = p.id ? ps.facts.find((x) => x.id === p.id) ?? fail(err("not_found", "Такого знания нет.")) : null;
      if (f) f.text = p.text;
      else ps.facts.unshift(f = { id: `n-${++this.seq}`, source: p.table ? p.source ?? "" : "", table: p.table ?? "", kind: "rule", text: p.text, status: "confirmed", basis: "", affectsNumbers: false, note: true, ...(p.column ? { column: p.column } : {}) });
      this.emit({ type: "knowledge.changed", project: ps.path, source: f.source }); return f;
    },
    "knowledge.noteDelete": (p: { project: string; id: string }) => {
      const ps = this.ps(p.project); ps.facts = ps.facts.filter((x) => x.id !== p.id);
      this.emit({ type: "knowledge.changed", project: ps.path, source: "" }); return {};
    },
    "analysis.create": (p: { project: string; title: string }) => {
      const ps = this.ps(p.project);
      const a: Analysis = { id: `an${++this.seq}`, title: p.title, params: [], steps: [], state: "not_checked", stale: false, conversation: [] };
      this.mutate(ps, () => ps.analyses.push(a));
      return a;
    },
    "analysis.get": (p: { project: string; analysis: string }) => syncAnalysis(this.analysis(this.ps(p.project), p.analysis)),
    "analysis.update": (p: { project: string; analysis: string; title?: string; params?: Param[] }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis);
      this.mutate(ps, () => { if (p.title) a.title = p.title; if (p.params) { a.params = p.params; a.steps.forEach((s) => { if (s.kind === "sql" && s.result) s.stale = true; }); } });
      return syncAnalysis(a);
    },
    "analysis.copy": (p: { project: string; analysis: string; title?: string }) => {
      const ps = this.ps(p.project); const src = this.analysis(ps, p.analysis);
      const a: Analysis = { ...structuredClone(src), id: `an${++this.seq}`, title: p.title ?? `${src.title}, копия`, conversation: [], steps: structuredClone(src.steps.filter((s) => !s.refs)).map((s) => ({ ...s, accepted: [], result: null, state: "not_checked" as const })) };
      this.mutate(ps, () => ps.analyses.push(a));
      return syncAnalysis(a);
    },
    "analysis.delete": (p: { project: string; analysis: string }) => { const ps = this.ps(p.project); this.mutate(ps, () => { ps.analyses = ps.analyses.filter((a) => a.id !== p.analysis); }); return project(ps); },
    "step.save": (p: { project: string; analysis: string; step: { id?: string; after?: string | null; title?: string; kind: "text" | "sql"; text?: string; sql?: string; source?: string; chart?: Step["chart"] | null } }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis); const d = p.step;
      this.mutate(ps, () => {
        let s = d.id ? a.steps.find((x) => x.id === d.id) : undefined;
        if (!s) {
          s = mkStep(`x${++this.seq}`, d.title ?? (d.kind === "sql" ? "Новый запрос" : "Заметка"), d.kind, { author: "user" });
          const i = d.after === null ? 0 : d.after ? a.steps.findIndex((x) => x.id === d.after) + 1 : a.steps.length;
          a.steps.splice(i, 0, s);
        }
        if (d.title !== undefined) s.title = d.title;
        if (d.text !== undefined) s.text = d.text;
        if (d.sql !== undefined && d.sql !== s.sql) {
          s.sql = d.sql; if (s.author === "agent") s.author = "agent_edited_by_user";
          s.accepted = [];
          const i = a.steps.indexOf(s); a.steps.slice(i + 1).forEach((x) => { if (x.result || x.kind === "text") x.stale = true; });
          s.result = null; s.error = undefined; s.state = "not_checked"; s.findings = [];
        }
        if (d.source !== undefined) s.source = d.source;
        if (d.chart !== undefined) s.chart = d.chart ?? undefined;
        if (s.kind === "sql" && !ps.kinds.has(s.id)) ps.kinds.set(s.id, "gen");
      });
      return syncAnalysis(a);
    },
    "step.move": (p: { project: string; analysis: string; step: string; after: string | null }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis);
      this.mutate(ps, () => { const s = this.stepOf(a, p.step); a.steps = a.steps.filter((x) => x !== s); const i = p.after ? a.steps.findIndex((x) => x.id === p.after) + 1 : 0; a.steps.splice(i, 0, s); });
      return syncAnalysis(a);
    },
    "step.delete": (p: { project: string; analysis: string; step: string }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis);
      this.mutate(ps, () => { const i = a.steps.findIndex((x) => x.id === p.step); a.steps.splice(i, 1); a.steps.slice(i).forEach((x) => { if (x.result) x.stale = true; }); });
      return syncAnalysis(a);
    },
    "step.run": (p: { project: string; analysis: string; step?: string; selection?: string }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis);
      const list = p.step ? [this.stepOf(a, p.step)] : a.steps.filter((s) => s.stale && s.kind === "sql");
      if (list.length === 0) { const jobId = this.nextJob(); setTimeout(() => this.emit({ type: "job.done", job: jobId }), 50); return { job: jobId }; }
      snapshot(ps);
      const ids = list.map((s) => this.runStep(ps, a, s, p.selection));
      return { job: ids[0]! };
    },
    "edit.undo": (p: { project: string }) => { const ps = this.ps(p.project); restore(ps, "undo"); this.emit({ type: "project.changed", project: ps.path }); return project(ps); },
    "edit.redo": (p: { project: string }) => { const ps = this.ps(p.project); restore(ps, "redo"); this.emit({ type: "project.changed", project: ps.path }); return project(ps); },
    "query.check": async (p: { sql: string }) => {
      await sleep(120);
      const bad = /ошибк|syntax/i.exec(p.sql);
      if (bad) return { findings: [], error: err("bad_sql", `Ошибка в запросе рядом с «${bad[0]}»`, { position: bad.index }) };
      const f = [];
      if (/select\s+\*/i.test(p.sql)) f.push({ id: "star", result: "warning" as const, title: "Выбраны все колонки", message: "Лишние колонки замедляют запрос и могут показать скрытое.", fix: "Перечислите нужные колонки." });
      if (!/where|limit/i.test(p.sql)) f.push({ id: "scan", result: "warning" as const, title: "Нет отбора и предела", message: "Запрос прочитает таблицу целиком.", fix: "Добавьте условие по периоду." });
      return { findings: f };
    },
    "job.cancel": (p: { job: string }) => { const j = this.jobs.get(p.job); if (j) j.cancelled = true; return {}; },
    "check.accept": (p: { project: string; analysis: string; step: string; check: string; reason: string }) => {
      const ps = this.ps(p.project); const a = this.analysis(ps, p.analysis); const s = this.stepOf(a, p.step);
      if (p.check === "Ч-01" || p.check === "Ч-18") fail(err("not_acceptable", "Эту проверку нельзя снять"));
      this.mutate(ps, () => { s.accepted = [...s.accepted.filter((x) => x.check !== p.check), { check: p.check, reason: p.reason, at: now() }]; refreshStep(ps, s); syncAnalysis(a); });
      return s;
    },
    "result.page": (p: { project: string; ref: string; offset: number; limit: number; sort?: { column: string; desc: boolean }; filter?: string }): ResultPage =>
      pageOf(this.ps(p.project).results.get(p.ref) ?? fail(err("result_gone", "Результат больше не хранится", { hint: "Выполните шаг заново." })), p),
    "result.passport": (p: { project: string; ref: string; column: string; key?: Record<string, Cell>; row?: number }) => {
      if ((p.key === undefined) === (p.row === undefined)) fail(err("bad_request", "Нужно ровно одно из полей key и row"));
      const ep = ED.passportOf(this.ps(p.project), p.ref, p.column, p.row);
      if (ep) return ep;
      const r = makePassport(this.ps(p.project), p.ref, p.column, p.key, p.row);
      if (!("verdict" in r)) throw r;
      return r;
    },
    "model.status": () => this.model,
    "model.configure": (p: { provider: "anthropic" | "openai_compat"; model: string; baseUrl?: string; key?: string; turnLimit: string; monthLimit: string; price?: ModelStatus["price"] }) => {
      const hasKey = !!p.key || this.model.hasKey;
      this.model = { ...this.model, configured: hasKey, provider: p.provider, model: p.model, baseUrl: p.baseUrl ?? null, hasKey, tested: false, missing: hasKey ? [] : ["key"], turnLimit: p.turnLimit, monthLimit: p.monthLimit, price: p.price ?? { input: "3.00", cached: "0.30", output: "15.00" } };
      return this.model;
    },
    "model.forget": () => { this.model = { ...this.model, configured: false, hasKey: false, tested: false, missing: ["key"], provider: null, model: null }; return this.model; },
    "model.test": async () => { await sleep(900); if (!this.model.hasKey) fail(err("no_key", "Ключ не задан")); this.model = { ...this.model, tested: true }; return this.model; },
    "agent.turns": (p: { project: string; dashboard: string }) => this.dashAgent.turns(this.ps(p.project), p.dashboard),
    "agent.decide": (p: { turn: string; accept: boolean; skip?: string[]; text?: string }) => this.dashAgent.decide(p.turn, p.accept, p.skip, p.text),
    "agent.undo": (p: { turn: string }) => this.dashAgent.undo(p.turn),
    "agent.start": (p: { project: string; analysis?: string; dashboard?: string; text: string; mode: "ask" | "work"; attach?: { kind: string; id: string; source?: string }[] }) => {
      const ps = this.ps(p.project);
      const tables = checkAttach(this, ps, p.attach ?? []); // отказ до обращения к модели
      if (p.dashboard) return this.dashAgent.start(ps, p.dashboard, p.text, p.attach?.find((x) => x.kind === "tile")?.id);
      return this.agent.start(ps, this.analysis(ps, p.analysis!), p.text, p.mode, tables);
    },
    "agent.steer": (p: { turn: string; text: string }) => (this.dashAgent.has(p.turn) ? this.dashAgent.steer(p.turn) : this.agent.steer(p.turn, p.text)),
    "agent.plan": (p: { turn: string; plan: Methods["agent.plan"][0]["plan"] }) => this.agent.setPlan(p.turn, p.plan),
    "agent.stop": (p: { turn: string }) => (this.dashAgent.has(p.turn) ? this.dashAgent.stop(p.turn) : this.agent.stop(p.turn)),
    "agent.answer": (p: { turn: string; option: string }) => this.agent.answer(p.turn, p.option),
    "edit.accept": (p: { project: string; analysis: string; edit: string }) => this.agent.decide(this.ps(p.project), this.analysis(this.ps(p.project), p.analysis), p.edit, true),
    "edit.reject": (p: { project: string; analysis: string; edit: string }) => this.agent.decide(this.ps(p.project), this.analysis(this.ps(p.project), p.analysis), p.edit, false),
    "dashboard.create": (p: { project: string; title: string }): Dashboard => { const ps = this.ps(p.project); const d: Dashboard = { id: `d${++this.seq}`, title: p.title, params: [], tiles: [], state: "not_checked", dataUntil: null, refreshedAt: null }; this.mutate(ps, () => ps.dashboards.push(d)); return d; },
    "dashboard.get": (p: { project: string; dashboard: string; live?: Live }) => {
      const ps = this.ps(p.project); const d = ps.dashboards.find((x) => x.id === p.dashboard) ?? fail(err("not_found", "Дашборда нет"));
      if (!d.tiles.some((x) => ED.SPECS[x.stepId])) return d;
      ED.recompute(ps, d); // сохранённые фильтры и период действуют всегда
      try { return p.live && (p.live.picks?.length || Object.keys(p.live.drill ?? {}).length) ? ED.liveView(ps, d, p.live) : d; } catch (e) { throw e as RpcError; }
    },
    "filter.columns": (p: { project: string; dashboard: string }) => ED.filterColumns(this.ps(p.project), this.ps(p.project).dashboards.find((x) => x.id === p.dashboard) ?? fail(err("not_found", "Дашборда нет"))),
    "filter.values": (p: { target: FilterTarget; search?: string }) => ED.filterValues(p.target, p.search),
    "period.presets": (p: { project: string }) => ED.presets(this.ps(p.project)),
    "result.pivot": (p: { project: string; ref: string; rows: string[]; cols: string[]; value: string }) => ED.pivot(p.ref, p.rows, p.cols, p.value, (r) => this.ps(p.project).results.get(r)),
    "result.waterfall": (p: { project: string; ref: string; x: string; value: string; total?: string }) => ED.waterfall(p.ref, p.x, p.value, p.total, (r) => this.ps(p.project).results.get(r)),
    "result.bins": (p: { project: string; ref: string; column: string; bins?: number }) => ED.bins(p.ref, p.column, p.bins, (r) => this.ps(p.project).results.get(r)),
    "result.rows": (p: { project: string; ref: string; column: string; row: number; limit?: number }) => ED.rowsBehind(p.ref, p.column, p.row, p.limit),
    "dashboard.save": (p: { project: string; dashboard: string; title?: string; params?: Param[]; filters?: DashFilter[]; tiles?: Dashboard["tiles"]; pages?: Dashboard["pages"]; layout?: 2 }) => {
      const ps = this.ps(p.project); const d = ps.dashboards.find((x) => x.id === p.dashboard) ?? fail(err("not_found", "Дашборда нет"));
      if (p.tiles?.some((t) => (t.kind === "title" || t.kind === "text") && !(t.text ?? "").trim() && t.kind === "title")) fail(err("bad_request", "У заголовка нет текста"));
      this.mutate(ps, () => {
        if (p.title) d.title = p.title;
        if (p.params) d.params = p.params;
        if (p.filters) d.filters = p.filters;
        if (p.pages) d.pages = p.pages;
        if (p.layout) d.layout = p.layout;
        if (p.tiles) d.tiles = p.tiles.map((t) => {
          const old = d.tiles.find((x) => x.id === t.id);
          const textual = t.kind === "title" || t.kind === "text";
          const st = textual ? undefined : ps.analyses.find((a) => a.id === t.analysisId)?.steps.find((s) => s.id === t.stepId);
          const res = st?.result ? ps.results.get(st.result.ref) : null;
          const kept = old && !textual ? { pick: old.pick, kinds: old.kinds, ownSql: old.ownSql } : {};
          const base = { ...kept, ...t, chart: t.view ?? st?.chart ?? old?.chart ?? { type: "table" as const, y: [] }, result: textual ? null : st?.result ?? null, state: textual ? "clean" as const : st?.state ?? "not_checked" as const, stale: textual ? false : st?.stale ?? false, preview: res ? Array.from({ length: Math.min(res.total, 12) }, (_, i) => res.rowAt(i)) : [], error: old?.error };
          if (!t.view) delete (base as { view?: unknown }).view;
          if (!t.compare) delete (base as { compare?: unknown }).compare;
          return base;
        });
        if (d.tiles.some((x) => ED.SPECS[x.stepId])) ED.recompute(ps, d);
      });
      return d;
    },
    "dashboard.tile": (p: TileReq) => saveTile(this, this.ps(p.project), p),
    "dashboard.refresh": (p: { project: string; dashboard: string; live?: Live; tiles?: string[] }) => {
      const ps = this.ps(p.project); const d = ps.dashboards.find((x) => x.id === p.dashboard) ?? fail(err("not_found", "Дашборда нет"));
      const jobId = this.nextJob(); const job = this.jobs.get(jobId)!;
      if (!p.live && !p.tiles) d.params = ED.applyPresets(ps, d.params); // «Обновить» пересчитывает даты быстрых периодов
      void (async () => {
        for (let i = 0; i < d.tiles.length; i++) {
          if (p.tiles && !p.tiles.includes(d.tiles[i]!.id)) continue;
          if (job.cancelled) return this.emit({ type: "job.done", job: jobId, error: err("canceled", "Остановлено") });
          const tstep = ps.analyses.find((a) => a.id === d.tiles[i]!.analysisId)?.steps.find((x) => x.id === d.tiles[i]!.stepId);
          if (tstep && !(await this.learnFor(ps, tstep.source, tstep.sql ?? "", jobId, job))) return this.emit({ type: "job.done", job: jobId, error: err("canceled", "Остановлено") });
          this.emit({ type: "job.progress", job: jobId, done: i, total: d.tiles.length, text: d.tiles[i]!.title });
          await sleep(450);
          const t = d.tiles[i]!;
          if (ps.demo.id === "ads" && i === 2) { t.error = err("file_missing", "Файл «Расходы на рекламу.xlsx» не найден на этом компьютере", { hint: "Укажите файл заново на экране «Источники»." }); t.state = "blocked"; }
          else { t.error = undefined; t.stale = false; }
          this.emit({ type: "dashboard.changed", project: ps.path, dashboard: d.id });
        }
        d.refreshedAt = now();
        d.state = d.tiles.some((t) => t.error) ? "blocked" : d.tiles.some((t) => t.state === "warning") ? "warning" : "clean";
        this.emit({ type: "dashboard.changed", project: ps.path, dashboard: d.id });
        this.emit({ type: "job.done", job: jobId });
      })();
      return { job: jobId };
    },
    "dashboard.copy": (p: { project: string; dashboard: string; title?: string }): Dashboard => {
      const ps = this.ps(p.project); const src = ps.dashboards.find((x) => x.id === p.dashboard) ?? fail(err("not_found", "Дашборда нет"));
      const d: Dashboard = { ...structuredClone(src), id: `d${++this.seq}`, title: p.title ?? `${src.title}, копия` };
      this.mutate(ps, () => ps.dashboards.push(d)); return d;
    },
    "dashboard.delete": (p: { project: string; dashboard: string }) => { const ps = this.ps(p.project); this.mutate(ps, () => { ps.dashboards = ps.dashboards.filter((d) => d.id !== p.dashboard); }); return project(ps); },
    "table.list": (p: { project: string; source?: string; search?: string }) => listTables(this, this.ps(p.project), p),
    "table.rows": (p: { project: string; source: string; table: string; limit: number }) => tableRows(this, this.ps(p.project), p),
    "source.grant": (p: { project: string; source: string; schemas?: string[] }) => grantSql(this, this.ps(p.project), p),
    "dashboard.options": (p: { project: string; source: string; table: string }) => {
      const ps = this.ps(p.project);
      const src = srcFor(this, ps, p.source, p.table) ?? fail(err("not_found", "Источника нет"));
      const options = buildOptionsFor(this, ps, src, p.table); // отказ сразу, без изучения
      const jobId = this.nextJob();
      void (async () => {
        const map = this.lz.get(this.lzKey(ps.path, src.id));
        if (map?.get(p.table)?.state === "no") {
          this.emit({ type: "job.progress", job: jobId, done: 0, total: null, text: `Первый раз читаю таблицу ${p.table}: ключи, даты, связи` });
          await sleep(700);
          this.markLearned(ps, src, p.table);
        } else await sleep(200);
        this.emit({ type: "build.options", job: jobId, options });
        this.emit({ type: "job.done", job: jobId });
      })();
      return { job: jobId };
    },
    "dashboard.build": (p: { project: string; source: string; table: string; title: string; plan: BuildPlan }) => buildDashboard(this, this.ps(p.project), p),
    "diag.report": () => ({ text: this.diagText(), suggestedName: "provenum-report" }),
    "diag.save": (p: { path: string }) => ({ path: p.path }),
    "diag.client": (p: { kind: string; name: string; where: string }) => { this.diag.push(`client ${p.kind} ${p.name} ${p.where}`); return {}; },
    "export.preview": (p: { project: string; what: { analysis?: string; dashboard?: string }; format: "html" | "xlsx" }) => {
      const ps = this.ps(p.project);
      const items = p.what.analysis
        ? this.analysis(ps, p.what.analysis).steps.filter((s) => s.result).map((s) => ({ title: s.title, result: s.result! }))
        : (ps.dashboards.find((d) => d.id === p.what.dashboard)?.tiles ?? []).filter((t) => t.result).map((t) => ({ title: t.title, result: t.result! }));
      return {
        files: [p.format === "html" ? "report.html" : "report.xlsx"],
        tables: items.map((s) => ({ title: s.title, rows: s.result.rows, columns: s.result.columns.map((c) => c.name) })),
        warnings: ps.dateChoice == null ? ["Месяц определён по предположению: оно попадёт в файл рядом с числами."] : [],
        hiddenColumns: ps.sources.flatMap((s) => s.hidden),
      };
    },
    "export.create": (p: { path: string }) => ({ path: p.path }),
    "journal.list": (p: { project: string; offset: number; limit: number }) => { const j = this.ps(p.project).journal; return { turns: j.slice(p.offset, p.offset + p.limit), total: j.length }; },
    "journal.sent": (p: { project: string; turn: string }) => this.ps(p.project).sent.get(p.turn) ?? [],
  };
}

// --- страница результата: сортировка и отбор поверх строк по номеру
function pageOf(res: Res, p: { offset: number; limit: number; sort?: { column: string; desc: boolean }; filter?: string }): ResultPage {
  const limit = Math.min(p.limit, 1000);
  let order: ArrayLike<number> | null = null;
  const filt = (p.filter ?? "").trim().toLowerCase();
  const key = `${p.sort?.column ?? ""}|${p.sort?.desc ? 1 : 0}|${filt}`;
  if (p.sort || filt) {
    order = res.sortCache.get(key) ?? null;
    if (!order) {
      let idx: number[];
      if (filt) {
        idx = [];
        for (let i = 0; i < res.total; i++) if (res.rowAt(i).some((c) => String(c ?? "").toLowerCase().includes(filt))) idx.push(i);
      } else idx = Array.from({ length: res.total }, (_, i) => i);
      if (p.sort) {
        const ci = res.columns.findIndex((c) => c.name === p.sort!.column);
        const num = !!res.columns[ci] && ["integer", "decimal", "float"].includes(res.columns[ci]!.type);
        const sgn = p.sort.desc ? -1 : 1;
        const vals = new Map<number, Cell>();
        const val = (i: number) => { let v = vals.get(i); if (v === undefined) { v = res.rowAt(i)[ci] ?? null; vals.set(i, v); } return v; };
        idx.sort((a, b) => {
          const x = val(a), y = val(b);
          const r = num ? Number(x) - Number(y) : String(x).localeCompare(String(y), "ru");
          return (r || a - b) * sgn;
        });
      }
      res.sortCache.set(key, idx);
      if (res.sortCache.size > 4) res.sortCache.delete(res.sortCache.keys().next().value as string);
      order = idx;
    }
  }
  const total = order ? order.length : res.total;
  const rows: Cell[][] = [], index: number[] = [];
  for (let i = p.offset; i < Math.min(total, p.offset + limit); i++) { const k = order ? order[i]! : i; index.push(k); rows.push(res.rowAt(k)); }
  return { ref: res.ref, offset: p.offset, rows, index, total };
}

function fileInspect(p: { path: string; sheet?: string; headerRow?: number; encoding?: string; delimiter?: string; decimal?: "," | "."; answers?: Record<string, string> }): FileInspect {
  const name = p.path.split(/[\\/]/).pop() ?? p.path;
  // файлы «Даты…» и «Итого…»: просмотр показывает, что загрузится при текущих ответах (loaded)
  if (/^(даты|итого)/i.test(name)) {
    const a = p.answers ?? {};
    if (/^даты/i.test(name)) {
      const raw = [["03/04/2024", "10"], ["05/04/2024", "20"]];
      const iso = (s: string) => { const [x, y, z] = s.split("/"); return a.date_order === "month" ? `${z}-${x}-${y}` : `${z}-${y}-${x}`; };
      return {
        path: p.path, name, sheets: [], sheet: null, headerRow: 1, encoding: "utf-8", delimiter: ";", decimal: ",",
        columns: [{ name: "дата", type: "date", include: true }, { name: "сумма", type: "integer", include: true }],
        preview: raw, rows: 2, view: "v:dates",
        loaded: raw.map(([d, n]) => (a.date_order ? [iso(d!), n!] : [d!, n!])),
        issues: [{ id: "date_order", code: "date_order", message: "дата: даты подходят и под «день.месяц», и под «месяц/день»", column: "дата", required: true, choices: [{ id: "day", label: "Сначала день: 03/04/2024 это 3 апреля" }, { id: "month", label: "Сначала месяц: 03/04/2024 это 4 марта" }] }],
      };
    }
    // «Итого» далеко в файле: в просмотр попадает после первых строк, с номером записи
    const raw = [["А", "10"], ["Б", "20"], ["Итого", "30"]];
    return {
      path: p.path, name, sheets: [], sheet: null, headerRow: 1, encoding: "utf-8", delimiter: ";", decimal: ",",
      columns: [{ name: "город", type: "text", include: true }, { name: "сумма", type: "integer", include: true }],
      preview: raw, previewAt: [1, 2, 80], rows: 79, view: "v:totals",
      loaded: raw.map((r, i) => (a.totals === "drop" && i === 2 ? null : [r[0]!, r[1]!])),
      issues: [{ id: "totals", code: "totals", message: "Найдено строк «Итого/Всего»: 1", required: true, choices: [{ id: "drop", label: "Исключить такие строки" }, { id: "keep", label: "Оставить" }] }],
    };
  }
  // «город;сумма / 1;Алматы;100»: ответ о первой колонке меняет имена колонок, поэтому осмотр повторяется с ответом
  if (/^город/i.test(name)) {
    const a = p.answers?.layout;
    const first = a === "city" ? "Город" : a === "code" ? "Код" : "Колонка 1";
    return {
      path: p.path, name, sheets: [], sheet: null, headerRow: 1, encoding: "utf-8", delimiter: ";", decimal: ",",
      view: `v:${a ?? "none"}`,
      columns: [{ name: first, type: a === "code" ? "integer" : "text", include: true }, { name: "Сумма", type: "decimal", include: true }],
      preview: [[a === "code" ? 1 : "Алматы", "100"], [a === "code" ? 2 : "Астана", "250"]], rows: 2,
      issues: [{ id: "layout", code: "layout", message: "Первая колонка: это город или код?", required: true, reinspect: true, choices: [{ id: "city", label: "Название города", example: "Алматы" }, { id: "code", label: "Числовой код", example: "1" }] }],
    };
  }
  const csv = /\.csv$/i.test(name);
  if (!/\.(xlsx|xls|csv)$/i.test(name)) throw err("file_unreadable", "Этот тип файла программа не читает", { hint: "Нужен Excel или CSV." });
  const sheets = csv ? [] : ["Лист1", "Справочник"];
  const sheet = csv ? null : p.sheet ?? "Лист1";
  const headerRow = p.headerRow ?? 1;
  const base = DEMOS[2]!.tables[0]!.cols;
  const cols: [string, string][] = sheet === "Справочник" ? [["Канал", "text"], ["Тип", "text"]] : base;
  const types: Record<string, FileInspect["columns"][number]["type"]> = { integer: "integer", text: "text", date: "date", decimal: "decimal" };
  const A = DEMOS[2]!.A, B = DEMOS[2]!.B;
  const rows: Cell[][] = Array.from({ length: 8 }, (_, i) => cols.map(([n, t]) => t === "integer" ? 7731 + i : t === "date" ? `2026-11-0${(i % 8) + 1}` : n === "Канал" ? A[i % 5]! : n === "Дубль" ? (i === 5 ? "Дубль" : null) : n === "Телефон" ? "+7 7•• •••" : n === "Кампания" ? B[i % 3]! : `Тип ${i + 1}`));
  return {
    path: p.path, name, sheets, sheet, headerRow, encoding: csv ? p.encoding ?? "utf-8" : undefined, delimiter: csv ? p.delimiter ?? ";" : undefined, decimal: csv ? p.decimal ?? "," : undefined,
    columns: cols.map(([n, t], i) => ({ name: headerRow >= 1 ? n : `Столбец ${i + 1}`, type: types[t] ?? "text", include: !/Телефон/.test(n) })),
    preview: rows, rows: sheet === "Справочник" ? 12 : 31480,
    issues: sheet === "Справочник" ? [] : [
      { id: "dates", code: "mixed_dates", message: "В колонке «Дата обработки» часть дат записана текстом", column: "Дата обработки", required: true, choices: [{ id: "date", label: "Прочитать как даты", example: "«03.11.2026» станет датой 3 ноября" }, { id: "text", label: "Оставить текстом", example: "по этой колонке нельзя будет считать периоды" }] },
      { id: "amounts", code: "comma_amounts", message: "В колонке «Сумма» часть чисел записана с запятой, часть с точкой", column: "Сумма", required: true, choices: [{ id: "comma", label: "Запятая — десятичный знак", example: "«1 234,5» станет 1234,5" }, { id: "dot", label: "Точка — десятичный знак", example: "«1,234.5» станет 1234,5" }] },
      { id: "dups", code: "dup_marker", message: "Пометка «Дубль» есть у 214 строк", column: "Дубль", required: false, choices: [{ id: "skip", label: "Не брать помеченные строки" }, { id: "keep", label: "Брать все строки" }] },
      { id: "bad_rows", code: "bad_rows", message: "Строк с неверным числом колонок или кавычек: 12. Они не войдут в таблицу (число будет в отчёте загрузки).", required: true, choices: [{ id: "skip", label: "Пропустить эти строки" }] },
      { id: "totals", code: "totals", message: "Найдено строк «Итого/Всего»: 3; без ответа они были бы выброшены или посчитаны дважды", required: true, choices: [{ id: "drop", label: "Исключить такие строки" }, { id: "keep", label: "Оставить" }] },
      { id: "code_as_text", code: "code_as_text", message: "Колонка похожа на код (ведущие нули, длинный номер или имя): оставлена текстом", column: "Номер", required: false },
      { id: "empty_rows", code: "empty_rows", message: "В конце листа 3 пустые строки, они будут пропущены", required: false },
    ],
  };
}

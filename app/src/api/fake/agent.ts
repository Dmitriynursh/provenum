// Поддельный агент: записанный ход без обращения к модели. Только для разработки и тестов.
import type { Activity, Analysis, PlanItem, TableRef, Turn } from "../types";
import { type PState, answerText, clone, err, execStep, mkStep, now, refreshStep, syncAnalysis } from "./engine";
import type { FakeCore } from "./index";

interface Run { ps: PState; a: Analysis; turn: Turn; timers: number[]; resume: (() => void) | null; stopped: boolean }

export class Agent {
  runs = new Map<string, Run>();
  n = 0;
  constructor(private core: FakeCore) {}

  private push(r: Run) {
    this.core.emit({ type: "agent.turn", project: r.ps.path, analysis: r.a.id, turn: clone(r.turn) });
  }
  private at(r: Run, ms: number, fn: () => void) {
    r.timers.push(window.setTimeout(() => { if (!r.stopped) fn(); }, ms));
  }

  start(ps: PState, a: Analysis, text: string, mode: "ask" | "work", tables: TableRef[] = [], replaces?: string): Turn {
    if (!this.core.model.configured) throw err("no_model", "Модель не подключена", { hint: "Подключите модель в настройках." });
    const d = ps.demo;
    const turn: Turn = {
      id: `turn-${++this.n}`, text, mode, startedAt: now(), status: "running",
      plan: [["Найти нужные данные и дату"], [`Посчитать ${d.by}`], ["Разложить самое большое изменение"], ["Проверить, что части сходятся"]].map((x, i) => ({ id: `p${i}`, text: x[0]!, status: i === 0 ? "doing" as const : "todo" as const })),
      activity: [], question: null, edits: [], answer: null, reason: "", model: this.core.model.model ?? "", ...(replaces ? { replaces } : {}), ...(tables.length ? { tables } : {}),
      usage: { steps: 0, inputTokens: 0, cachedTokens: 0, outputTokens: 0, money: "0.00", currency: "USD", seconds: 0 },
    };
    a.conversation.push(turn);
    const r: Run = { ps, a, turn, timers: [], resume: null, stopped: false };
    this.runs.set(turn.id, r);
    this.push(r);
    this.script(r);
    return clone(turn);
  }

  private act(r: Run, kind: Activity["kind"], title: string, detail: string, seconds: number | null, stepId?: string): Activity {
    const a: Activity = { id: `a${r.turn.activity.length + 1}`, kind, title, detail, status: "running", seconds: null, stepId };
    r.turn.activity.push(a);
    r.turn.usage.steps += 1; r.turn.usage.inputTokens += 2600; r.turn.usage.cachedTokens += 1800; r.turn.usage.outputTokens += 170;
    r.turn.usage.money = (0.008 * r.turn.usage.steps).toFixed(2);
    this.push(r);
    this.at(r, 700, () => { a.status = "done"; a.seconds = seconds; this.push(r); });
    return a;
  }
  private plan(r: Run, i: number) {
    r.turn.plan.forEach((p, k) => { if (p.status === "removed") return; p.status = k < i ? "done" : k === i ? "doing" : "todo"; });
  }
  private finish(r: Run, status: Turn["status"], reason = "") {
    r.turn.status = status; r.turn.reason = reason;
    if (status === "limit" && !r.turn.reasonCode) r.turn.reasonCode = "turn_limit";
    r.turn.plan.forEach((p) => { if (p.status === "doing") p.status = status === "answered" ? "done" : "todo"; if (status === "answered" && p.status === "todo") p.status = "done"; });
    r.turn.usage.seconds = Math.round((Date.now() - new Date(r.turn.startedAt).getTime()) / 1000);
    r.ps.journal.unshift({ id: `j-${r.turn.id}-${Date.now()}`, analysisId: r.a.id, text: r.turn.text, status, startedAt: r.turn.startedAt, usage: clone(r.turn.usage), queries: r.turn.activity.filter((x) => x.kind === "query").length, sentSummary: "Схема данных и итоги по группам. Отдельные записи не уходят." });
    this.core.emit({ type: "project.changed", project: r.ps.path });
    this.push(r);
  }

  private script(r: Run) {
    const { ps, turn } = r;
    const d = ps.demo;
    const txt = turn.text.toLowerCase();
    const t = (ms: number, fn: () => void) => this.at(r, ms, fn);
    this.act(r, "read", `Прочитал описание ${d.tables.length} таблиц`, `${d.tables.map((x) => x.name).slice(0, 3).join(", ")}. Строки таблиц модели не отправлялись.`, 0.2);
    // состав данных: ответ по названиям и описаниям, без чисел о данных
    if (/что есть|какие данные|что в базе|состав данных|какие таблицы/.test(txt)) {
      const names = (turn.tables?.length ? turn.tables.map((x) => x.name) : d.tables.map((x) => x.name));
      t(1100, () => { this.act(r, "read", "Прочитал названия и описания таблиц", "Сами данные не читались.", 0.1); });
      t(2000, () => { turn.answer = { text: `В источнике есть таблицы: ${names.join(", ")}. Это ответ по названиям и описаниям колонок: чисел о данных в нём нет.`, refs: {}, assumptions: [], notDone: [], catalogOnly: true }; this.finish(r, "answered"); });
      return;
    }
    if (/остатк|1 ноября|ожидан|прибыл/.test(txt)) {
      t(1100, () => { this.act(r, "think", "Проверил, есть ли нужные данные", "Нужной истории по дням в данных нет.", null); });
      t(2000, () => { turn.answer = { text: d.no.text, refs: {}, assumptions: [], notDone: [d.no.head] }; this.finish(r, "declined", d.no.head); });
      return;
    }
    if (/дорого|предел|limit/.test(txt)) {
      t(1100, () => { this.act(r, "query", "Запрос: большая выборка", "Читаю много строк, расход растёт.", 1.4); });
      t(2200, () => this.finish(r, "limit", "Достигнут предел расхода на один вопрос: 0,50 $. Сделанное сохранено."));
      return;
    }
    // причины остановки от службы словами: проверка окна по ключевым словам вопроса
    const codes: Record<string, [string, string]> = {
      model_auth: ["error", "Модель не приняла ключ: проверьте ключ в настройках модели."],
      model_connection: ["error", "Нет связи с моделью: проверьте подключение к сети и повторите."],
      model_protocol: ["error", "Модель ответила в неожиданном виде. Повторите вопрос."],
      month_limit: ["limit", "Достигнут предел расхода за месяц: 20,00 $."],
    };
    const code = Object.keys(codes).find((c) => txt.includes(c));
    if (code) {
      t(1000, () => { r.turn.reasonCode = code as never; this.finish(r, codes[code]![0] as never, codes[code]![1]); });
      return;
    }
    if (/сбой|error|ошибка модели/.test(txt)) {
      t(1100, () => this.finish(r, "error", "Модель не ответила. Попробуйте ещё раз или проверьте подключение."));
      return;
    }
    t(1000, () => { this.plan(r, 1); this.act(r, "think", `Есть две даты, взял: ${d.dateNames[0]}`, `Есть ещё ${d.dateNames[1]}. Выбранная заполнена у всех ${d.own}, вторая у 97 %. Это предположение, спрошу вас в конце.`, null); });
    t(2000, () => { this.act(r, "query", `Запрос: ${d.metric.toLowerCase()} ${d.by}`, `Вернулось ${d.A.length} строк.`, 0.4, "a").note = "Сначала общий итог по группам, потом разложу самое большое изменение."; this.core.emit({ type: "agent.text", project: ps.path, turn: turn.id, text: "Считаю по группам, затем разложу самое большое изменение. Пока самый большой спад — {{}}, итог проверяю", draft: true }); });
    t(3000, () => { this.plan(r, 2); this.act(r, "fix", "Исправил: в данных нашлось лишнее", "Проверка нашла строки, которые не должны входить в расчёт. Добавил отбор и выполнил запрос заново.", null, "a"); });
    t(4000, () => { this.act(r, "query", `Запрос: ${d.A[1]} ${d.catBy}`, `Вернулось ${d.B.length} строк. Выбрано самое большое снижение.`, 0.3, "b"); });
    t(5000, () => {
      this.plan(r, 3);
      this.act(r, "check", "Проверил: ничего не посчитано дважды", `Части сходятся с общим итогом по строке «${d.A[1]}».`, 0.6);
      if (turn.mode === "work") {
        const s = mkStep(`ag${this.n}-${turn.activity.length}`, `Заметка агента: ${turn.text.slice(0, 40)}`, "sql", { sql: `SELECT date_trunc('month', ${d.dateCols[ps.dateChoice ?? 0]}) AS месяц, ${d.sql.g}\nFROM ${d.sql.f}\nGROUP BY 1`, source: "s1", author: "agent", chart: { type: "line", x: "месяц", y: [d.metric.toLowerCase()] } });
        ps.kinds.set(s.id, "gen");
        const res = execStep(ps, s);
        if (!("code" in res)) { s.result = res.info; refreshStep(ps, s); }
        r.a.steps.push(s); syncAnalysis(r.a);
        this.core.emit({ type: "step.changed", project: ps.path, analysis: r.a.id, step: clone(s) });
        const stepA = r.a.steps.find((x) => x.id === "a");
        if (stepA) {
          const before = { id: "a", title: stepA.title, kind: "sql" as const, sql: stepA.sql, source: "s1" };
          const after = { ...before, sql: `${stepA.sql}\n  AND ${d.dateCols[ps.dateChoice ?? 0]} IS NOT NULL` };
          turn.edits.push({ id: `e${this.n}`, stepId: "a", stepTitle: stepA.title, before, after, status: "proposed", reason: "Строки без даты не относятся ни к одному месяцу, их лучше не считать." });
        }
        this.core.emit({ type: "project.changed", project: ps.path });
      }
      this.push(r);
    });
    t(5900, () => {
      if (ps.dateChoice == null && turn.mode === "work") {
        turn.status = "waiting";
        turn.question = clone(ps.questions[0]!);
        this.push(r);
        r.resume = () => this.complete(r);
      } else this.complete(r);
    });
  }

  private complete(r: Run) {
    const { ps, turn } = r;
    this.act(r, "write", "Собрал ответ со ссылками на результаты", "Все числа в тексте подставлены программой из результатов запросов.", 0.1, "t");
    this.at(r, 800, () => {
      const ans = answerText(ps);
      turn.answer = { text: ans.text, refs: ans.refs, assumptions: ps.dateChoice == null ? [`Месяц определён по ${ps.demo.dates[0]}`] : [], notDone: [ps.demo.unknown] };
      turn.question = null;
      this.finish(r, "answered");
    });
  }

  steer(id: string, text: string): Turn {
    const r = this.get(id);
    r.turn.plan.push({ id: `p${r.turn.plan.length}`, text: `Учесть: ${text}`, status: "todo" });
    this.act(r, "think", "Учёл дополнение", text, null);
    this.push(r);
    return clone(r.turn);
  }
  setPlan(id: string, plan: PlanItem[]): Turn { const r = this.get(id); r.turn.plan = plan; this.push(r); return clone(r.turn); }
  stop(id: string): Turn {
    const r = this.get(id);
    r.stopped = true; r.timers.forEach((x) => clearTimeout(x));
    r.turn.activity.forEach((a) => { if (a.status === "running") a.status = "failed"; });
    this.finish(r, "stopped", "Остановлено. Сделанное сохранено.");
    return clone(r.turn);
  }
  answer(id: string, option: string): Turn {
    const r = this.get(id);
    this.core.table["knowledge.answer"]({ project: r.ps.path, question: "q-date", option });
    r.turn.status = "running"; r.turn.question = null;
    this.push(r);
    r.resume?.(); r.resume = null;
    return clone(r.turn);
  }
  decide(ps: PState, a: Analysis, editId: string, ok: boolean): Analysis {
    const turn = a.conversation.flatMap((t) => t).find((t) => t.edits.some((e) => e.id === editId));
    const e = turn?.edits.find((x) => x.id === editId);
    if (!turn || !e) throw err("not_found", "Правки нет");
    e.status = ok ? "accepted" : "rejected";
    if (ok) {
      const s = a.steps.find((x) => x.id === e.stepId)!;
      s.sql = e.after.sql; s.author = "agent_edited_by_user";
      s.result = null; s.state = "not_checked"; s.findings = [];
      a.steps.slice(a.steps.indexOf(s) + 1).forEach((x) => { if (x.result || x.kind === "text") x.stale = true; });
    }
    syncAnalysis(a);
    this.core.emit({ type: "project.changed", project: ps.path });
    this.core.emit({ type: "agent.turn", project: ps.path, analysis: a.id, turn: clone(turn) });
    return a;
  }
  private get(id: string): Run { const r = this.runs.get(id); if (!r) throw err("not_found", "Хода нет"); return r; }
}

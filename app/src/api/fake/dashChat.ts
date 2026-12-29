// Подставной разговор на дашборде: записанный ход без модели, чтобы посмотреть и проверить окно. Числа выдуманы.
import type { Board, BoardItem, Dashboard, TilePick, Turn } from "../types";
import { type PState, clone, err, now } from "./engine";
import type { FakeCore } from "./index";
import { saveTile } from "./tile";
import { buildOptionsFor } from "./tables";

interface Run { ps: PState; d: Dashboard; turn: Turn; timers: number[]; plan: Plan[]; before: string | null }
interface Plan { item: BoardItem; run: () => void }

export class DashAgent {
  private runs = new Map<string, Run>();
  private chats = new Map<string, Turn[]>();
  private n = 0;
  constructor(private core: FakeCore) {}

  turns(ps: PState, did: string): Turn[] { return clone(this.chats.get(`${ps.path}|${did}`) ?? []); }
  has(turn: string): boolean { return this.runs.has(turn); }
  private push(r: Run) { this.core.emit({ type: "agent.turn", project: r.ps.path, analysis: "", dashboard: r.d.id, turn: clone(r.turn) }); }
  private at(r: Run, ms: number, fn: () => void) { r.timers.push(window.setTimeout(fn, ms)); }
  private act(r: Run, title: string, detail: string) { r.turn.activity.push({ id: `a${r.turn.activity.length + 1}`, kind: "read", title, detail, status: "done", seconds: 0.2 }); r.turn.usage.steps += 1; r.turn.usage.inputTokens += 2400; r.turn.usage.outputTokens += 160; r.turn.usage.money = (0.008 * r.turn.usage.steps).toFixed(2); this.push(r); }

  start(ps: PState, did: string, text: string, tile?: string, replaces?: string): Turn {
    if (!this.core.model.configured) throw err("no_model", "Модель не подключена", { hint: "Подключите модель в настройках." });
    const d = ps.dashboards.find((x) => x.id === did);
    if (!d) throw err("not_found", "Дашборда нет");
    const turn: Turn = { id: `dturn-${++this.n}`, text, mode: "work", startedAt: now(), status: "running", plan: [], activity: [], question: null, edits: [], answer: null, reason: "", model: this.core.model.model ?? "", ...(replaces ? { replaces } : {}), dashboard: did, boards: [], usage: { steps: 0, inputTokens: 0, cachedTokens: 0, outputTokens: 0, money: "0.00", currency: "USD", seconds: 0 } };
    const r: Run = { ps, d, turn, timers: [], plan: this.plan(ps, d, text.toLowerCase(), tile), before: null };
    this.runs.set(turn.id, r);
    const k = `${ps.path}|${did}`;
    this.chats.set(k, [...(this.chats.get(k) ?? []), turn]);
    this.push(r);
    this.at(r, 400, () => this.act(r, "Посмотрел дашборд и таблицы", "Названия, описания и настройки плиток. Строки таблиц модели не отправлялись."));
    this.at(r, 900, () => {
      const board: Board = { id: "b1", state: "proposed", items: r.plan.map((x) => x.item) };
      turn.boards = [board];
      if (r.plan.length === 1 && board.items[0]!.op !== "remove_tile") { this.apply(r, []); return; }
      turn.status = "waiting"; this.push(r);
    });
    return clone(turn);
  }

  private plan(ps: PState, d: Dashboard, txt: string, tile?: string): Plan[] {
    const src = ps.sources[0]!, table = ps.demo.tables[0]!.name, o = buildOptionsFor(this.core, ps, src, table);
    const m = o.measures[0] ?? null, dim = o.dims[0]?.column, date = o.dates[0]?.column ?? null;
    const pick = (over: Partial<TilePick>): TilePick => ({ source: src.id, table, date, grain: null, measures: [m ? { column: m.column, agg: m.agg } : { column: null, agg: "count" }], dims: [], ...over });
    const name = m?.label ?? "Количество";
    const add = (id: string, title: string, type: string, p: TilePick): Plan => ({ item: { id, op: "add_tile", title, type, detail: `${name} · ${table}`, page: null, size: { w: 6, h: 4 } }, run: () => { saveTile(this.core, ps, { project: ps.path, dashboard: d.id, pick: p, title, type: type as never }); } });
    const cur = d.tiles.find((x) => x.id === tile);
    if (cur && /убери|удали|remove/.test(txt)) return [{ item: { id: "c1", op: "remove_tile", tile: cur.id, title: cur.title }, run: () => { d.tiles = d.tiles.filter((x) => x.id !== cur.id); } }];
    if (cur) { const type = /круг|pie/.test(txt) ? "pie" : "bar"; return [{ item: { id: "c1", op: "change_tile", tile: cur.id, title: cur.title, type, detail: `${name} · ${table}`, was: { type: cur.chart.type } }, run: () => { saveTile(this.core, ps, { project: ps.path, dashboard: d.id, tile: cur.id, pick: pick({ dims: dim ? [dim] : [] }), type: type as never }); } }]; }
    if (/добавь|add/.test(txt)) return [add("c1", `${name} по признаку`, "bar", pick({ dims: dim ? [dim] : [] }))];
    return [add("c1", name, "number", pick({})), add("c2", `${name} по месяцам`, "line", pick({ grain: "month" })), add("c3", `${name}: первые 10`, "bar", pick({ dims: dim ? [dim] : [] }))];
  }

  private apply(r: Run, skip: string[]) {
    r.before = JSON.stringify(r.d.tiles);
    const b = r.turn.boards![0]!;
    this.core.mutate(r.ps, () => r.plan.filter((x) => !skip.includes(x.item.id)).forEach((x) => { const had = r.d.tiles.map((q) => q.id); x.run(); const made = r.d.tiles.find((q) => !had.includes(q.id)); if (made) x.item.tile = made.id; }));
    b.state = "applied"; b.items = r.plan.filter((x) => !skip.includes(x.item.id)).map((x) => x.item);
    r.turn.status = "running"; this.push(r);
    this.core.emit({ type: "dashboard.changed", project: r.ps.path, dashboard: r.d.id });
    this.at(r, 700, () => this.finish(r, "answered", "Готово: плитки посчитаны и проверены, числа смотрите на них."));
  }
  private finish(r: Run, status: Turn["status"], text = "", reason = "") {
    r.turn.status = status; r.turn.reason = reason; r.turn.usage.seconds = 3;
    if (text) r.turn.answer = { text, refs: {}, assumptions: [], notDone: [] };
    this.push(r);
  }
  private get(id: string): Run { const r = this.runs.get(id); if (!r) throw err("not_found", "Хода нет"); return r; }

  decide(id: string, accept: boolean, skip: string[] = [], text = ""): Turn {
    const r = this.get(id), b = r.turn.boards?.[0];
    if (!b || b.state !== "proposed") throw err("bad_request", "Этот список изменений уже решён.");
    if (accept) this.apply(r, skip);
    else { b.state = "declined"; r.turn.status = "running"; this.push(r); this.at(r, 500, () => this.finish(r, "answered", text ? "Понял. Опишите, что показать вместо этого." : "Хорошо, ничего не менял.")); }
    return clone(r.turn);
  }
  steer(id: string): Turn { return clone(this.get(id).turn); }
  stop(id: string): Turn {
    const r = this.get(id);
    r.timers.forEach((x) => clearTimeout(x));
    r.turn.boards?.forEach((b) => { if (b.state === "proposed") b.state = "discarded"; });
    this.finish(r, "stopped", "", "Остановлено. Сделанное сохранено.");
    return clone(r.turn);
  }
  undo(id: string): { turn: Turn; dashboard: Dashboard } {
    const r = this.get(id), b = r.turn.boards?.[0];
    if (!b || b.state !== "applied" || !r.before) throw err("bad_request", "Отменять нечего");
    this.core.mutate(r.ps, () => { r.d.tiles = JSON.parse(r.before!) as Dashboard["tiles"]; });
    b.state = "undone"; this.push(r);
    return { turn: clone(r.turn), dashboard: clone(r.d) };
  }
}

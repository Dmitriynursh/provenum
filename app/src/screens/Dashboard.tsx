import { defaultPeriod, latestDataUntil, periodBeyondData } from "../lib/params";
import { CaveatLine, useOpenQuestion } from "../ui/AnswerHere";
import { incompleteSegments, lastDay, spanOf } from "../lib/incomplete";
import { namer } from "../lib/names";
import { ParamMenu } from "../ui/ParamMenu";
import { useItemMenu } from "../ui/Items";
import { drafts } from "../lib/draft";
import { periodInvalid, periodProblem } from "../store/edits";
import { dashboardKey, isBlocking, saves } from "../lib/queue";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { call, toRpcError } from "../api/client";
import type { Analysis, Cell, DashFilter, DashPage, Dashboard, TilePick, DrillRef, Live, Param, PickRef, State, Tile } from "../api/types";
import { getLang, paramLabel, t, tp } from "../i18n";
import { formatCell, formatDate, formatDateValue, isNumericType, tidyCell } from "../lib/format";
import { COLS, clampBox, resolve } from "../lib/grid";
import { firstFree, toSave } from "../lib/tiles";
import { addDays } from "../lib/params";
import { calcTile, go, handleError, loadDashboard, openPassport, putProject, toast, waitJob } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { getPanels, hide as hidePanel, show as showPanel, usePanels } from "../lib/panels";
import { ChartView, type Point, useRows } from "../ui/ChartView";
import { ChartPanel } from "../ui/ChartPanel";
import { PageBar, type PageOps } from "../ui/PageBar";
import { PickPanel } from "../ui/TablePicker";
import { TileBuilder, firstPick, localType } from "../ui/TileBuilder";
import { addPage, adopt, copyPage, movePage, newId, putBack, removePage, renamePage, tidy, tilesOn } from "../lib/pages";
import { tableOptions } from "../lib/tableOptions";
import { planSteps } from "../lib/panelRules";
import { BigValue, bigColumns } from "../ui/BigValue";
import { CompareLine } from "../ui/CompareLine";
import { FilterBar } from "../ui/FilterBar";
import { type PointAction, PointMenu } from "../ui/PointMenu";
import { RowsDialog } from "../ui/RowsDialog";
import { Dialog, Dot, Empty, ErrorBox, Icon, MoreMenu, Skeleton, StateChips, StaleNote, fmtTime } from "../ui/kit";
import { Markdown } from "../lib/markdown";
import { Frame } from "./Frame";
import { DashChat, DashModelNeeded, DashStart, boardCount, liveTurn, loadDashTurns, pendingBoard, useDashTurns } from "./DashChat";
import { rememberTalk, startTalk } from "../lib/dashTalk";
import { DistrustDialog } from "./Step";

const ROW = 62, GAP = 10;
const isText = (x: Tile) => x.kind === "title" || x.kind === "text";
/** known — плитки, которые окно видело: чего в нём нет (добавила модель, пока человек правил), сохранение не стирает. */
interface Draft { tiles: Tile[]; params: Param[]; filters: DashFilter[]; pages: DashPage[]; known?: string[] }
/** Сохранённый дашборд как основа правок. Прежняя версия: полоса чисел занимала высокие плитки; показываем её низкой, новое расположение запишется с первой правкой. */
const draftOf = (d: Dashboard): Draft => {
  const pages = d.pages ?? [];
  const tiles = d.layout === 2 ? d.tiles : (pages.length ? pages.map((p) => p.id) : [undefined]).flatMap((p) => adopt(tilesOn(d.tiles, pages, p), isNumberTile));
  return { tiles, params: d.params, filters: d.filters ?? [], pages, known: d.tiles.map((x) => x.id) };
};

/** Следующий, более мелкий шаг дат для провала: год → квартал → месяц → день. */
export const nextGrain = (step: string | undefined): DrillRef["grain"] | null => (step === "year" ? "quarter" : step === "quarter" ? "month" : step === "month" || step === "week" ? "day" : null);
const parentStep = (g: DrillRef["grain"]): "year" | "quarter" | "month" => (g === "quarter" ? "year" : g === "month" ? "quarter" : "month");

function AddTile({ project, onAdd, onClose }: { project: string; onAdd: (a: Analysis, stepId: string) => void; onClose: () => void }) {
  const list = useStore((s) => s.project!.analyses).filter((a) => !a.forDashboard);
  const [full, setFull] = useState<Analysis[] | null>(null);
  useEffect(() => { void Promise.all(list.map((a) => call("analysis.get", { project, analysis: a.id }))).then(setFull).catch(handleError); }, [list.length, project]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Dialog title={t("dash.add.title")} onClose={onClose} footer={<button className="btn" onClick={onClose}>{t("common.cancel")}</button>}>
      {!full ? <Skeleton lines={3} /> : (
        <div className="list" style={{ maxHeight: 300, overflow: "auto" }}>
          {full.flatMap((a) => a.steps.filter((s) => s.kind === "sql" && s.result).map((s) => (
            <button key={`${a.id}-${s.id}`} className="li" onClick={() => onAdd(a, s.id)}><Icon n="dash" /><span className="grow"><b>{s.title}</b><br /><span className="mut sm">{a.title}</span></span></button>
          )))}
          {full.every((a) => !a.steps.some((s) => s.result)) && <Empty title={t("dash.add.empty")} />}
        </div>
      )}
    </Dialog>
  );
}

export function DashboardScreen({ id }: { id: string }) {
  const project = useStore((s) => s.project)!;
  const stored = useStore((s) => s.dashboards[id]);
  const lang = getLang();
  const [local, setLocal] = useState<Tile[] | null>(null);
  useSyncExternalStore(drafts.subscribe, drafts.version); // перерисовка при изменении черновика
  const [busy, setBusy] = useState<{ text: string; done: number; total: number | null } | null>(null);
  const [add, setAdd] = useState<"step" | "table" | "sql" | null>(null);
  const [retable, setRetable] = useState<string | null>(null); // какой плитке меняем таблицу; null — новая
  const [page, setPage] = useState<string | null>(null);
  const [note, setNote] = useState<{ tile: string; text: string } | null>(null);
  const [wish, setWish] = useState<{ tile: string; pick: TilePick } | null>(null); // выбор виден сразу, пока служба считает
  const seq = useRef(0);
  const [msg, setMsg] = useState("");
  const [exportAsk, setExportAsk] = useState(false);
  const [sel, setSel] = useState<string | null>(null); // выбранная плитка: справа её панель настройки
  const [picks, setPicks] = useState<PickRef[]>([]); // отбор щелчком: только на экране, в файл не пишется
  const [drill, setDrill] = useState<Record<string, DrillRef[]>>({});
  const [liveD, setLiveD] = useState<Dashboard | null>(null);
  const [full, setFull] = useState<string | null>(null); // плитка на весь экран
  const [present, setPresent] = useState(false); // дашборд без панелей
  const [ctx, setCtx] = useState<{ tile: Tile; pt: Point } | null>(null);
  const [rowsFor, setRowsFor] = useState<{ tile: Tile; ref: string; column: string; row: number; title: string } | null>(null);
  const [pointsFor, setPointsFor] = useState<Tile | null>(null);
  // пока открыта настройка плитки в узком окне, левая панель сама сворачивается и возвращается, если человек её не трогал
  const panels = usePanels();
  const [winW, setWinW] = useState(typeof innerWidth === "number" ? innerWidth : 1440);
  useEffect(() => { const f = () => setWinW(innerWidth); addEventListener("resize", f); return () => removeEventListener("resize", f); }, []);
  const passOpen = useStore((st) => !!st.passport); // паспорт числа закрывает собой настройку плитки: карандаш возвращает к ней
  // разговор справа: на широком экране открыт сам, на узком — по кнопке «Чат»; выбор человека запоминается
  const turns = useDashTurns(project.path, id);
  const live1 = liveTurn(turns), asks = !!pendingBoard(live1);
  const configured = !!useStore((st) => st.info?.model.configured);
  const [talk, setTalk0] = useState(() => startTalk(winW, configured));
  const setTalk = (on: boolean) => { rememberTalk(on); setTalk0(on); if (on) showPanel("R"); };
  const blank = !!stored && stored.tiles.length === 0 && turns.length === 0; // пустой дашборд: поле разговора посередине, вторая такая же панель не нужна
  const talkOn = talk && !blank && !present && !panels.hR;
  const coreDown = !!useStore((st) => st.coreStopped), wasDown = useRef(false);
  useEffect(() => {
    if (coreDown) { wasDown.current = true; return; }
    void loadDashTurns(project.path, id, wasDown.current).catch(handleError);
    wasDown.current = false;
  }, [project.path, id, coreDown]);
  useEffect(() => { if (asks) { setTalk0(true); showPanel("R"); } }, [asks]); // список изменений ждёт решения: его должно быть видно
  const needRoom = (!!sel || talkOn) && winW < 1280;
  const weHid = useRef(false), dismissed = useRef(false);
  useEffect(() => {
    if (needRoom && !panels.hL && !weHid.current && !dismissed.current) { weHid.current = true; hidePanel("L"); }
    else if (needRoom && weHid.current && !panels.hL) { weHid.current = false; dismissed.current = true; } // человек открыл панель сам: не мешаем
    else if (!needRoom) { dismissed.current = false; if (weHid.current) { weHid.current = false; if (getPanels().hL) showPanel("L"); } }
  }, [needRoom, panels.hL]);
  useEffect(() => () => { if (weHid.current && getPanels().hL) showPanel("L"); }, []);
  const [newFilter, setNewFilter] = useState<string | null>(null); // только что добавленный фильтр: сразу открыт выбор значений
  const menu = useItemMenu();
  const grid = useRef<HTMLDivElement>(null);
  const autoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  useEffect(() => () => { if (autoTimer.current) clearTimeout(autoTimer.current); }, []); // ушли с экрана: отложенный пересчёт не запускаем
  const computed = useRef<{ at: string | null; params: Param[] } | null>(null); // период, за который посчитаны плитки: по нему «неполный отрезок», а не по черновику
  const drag = useRef<{ id: string; mode: "move" | "size"; sx: number; sy: number; at: Tile["at"] } | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const presentBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (!stored) void loadDashboard(id); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setLocal(null); }, [stored]);
  useEffect(() => { setPicks([]); setDrill({}); setSel(null); setFull(null); setPresent(false); setPage(null); setNote(null); setWish(null); }, [id]);
  const dr = Object.fromEntries(Object.entries(drill).filter(([, s]) => s.length).map(([k, s]) => [k, s[s.length - 1]!]));
  const live: Live | undefined = picks.length || Object.keys(dr).length ? { picks, drill: dr } : undefined;
  const liveKey = JSON.stringify(live ?? null);
  const liveDone = useRef<string | null>(null); // какой временный вид досчитан последним: служба после расчёта шлёт «дашборд изменился», это не повод считать снова
  const [refreshed, setRefreshed] = useState(0); // сколько раз обновляли данные: после «Обновить» временный вид считается заново
  const refreshing = useRef(false);
  useEffect(() => {
    if (!live) { setLiveD(null); liveDone.current = null; return; }
    let dead = false;
    // отбор и провал считают только недостающее для временного вида: устаревшее досчитывает служба по dashboard.refresh с live
    (async () => {
      let r = await call("dashboard.get", { project: project.path, dashboard: id, live });
      const key = `${refreshed}|${liveKey}|${JSON.stringify(stored?.filters ?? [])}|${JSON.stringify(stored?.params ?? [])}`;
      if (!dead && !refreshing.current && liveDone.current !== key && r.tiles.some((x) => x.stale && !x.error && (x.kind ?? "step") === "step")) {
        liveDone.current = key;
        setLiveD(r); // пока считается, видны прежние числа с отметкой «устарело»
        const { job } = await call("dashboard.refresh", { project: project.path, dashboard: id, live });
        await waitJob(job);
        r = await call("dashboard.get", { project: project.path, dashboard: id, live });
      }
      if (!dead) setLiveD(r);
    })().catch((e) => {
      if (dead) return;
      const err = toRpcError(e);
      toast(err.message, "error"); // нельзя вывести колонку или провалиться: на экране ничего не меняется
      if (err.code === "cannot_pick") setPicks((p) => p.slice(0, -1)); else setDrill({});
    });
    return () => { dead = true; };
  }, [liveKey, stored, project.path, id, refreshed]); // eslint-disable-line react-hooks/exhaustive-deps
  // режим показа: панелей нет, Esc возвращает, фокус остаётся на кнопке
  useEffect(() => {
    document.body.toggleAttribute("data-present", present);
    return () => document.body.removeAttribute("data-present");
  }, [present]);
  useEffect(() => {
    if (!present && !full) return;
    const k = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (document.querySelector("[role=dialog][aria-modal]:not(.fulltile), [role=menu]")) return;
      e.preventDefault();
      if (full) { setFull(null); queueMicrotask(() => opener.current?.focus()); } else { setPresent(false); queueMicrotask(() => presentBtn.current?.focus()); }
    };
    addEventListener("keydown", k);
    return () => removeEventListener("keydown", k);
  }, [present, full]);
  // дашборд только что собран по таблице: плитки считает задание, ход виден сверху и на самих плитках
  const calcTiles = useStore((s) => s.calcTiles);
  const buildJob = useStore((s) => s.building[id]);
  useEffect(() => {
    if (!buildJob) return;
    let dead = false;
    setBusy({ text: "", done: 0, total: null });
    void waitJob(buildJob).catch(handleError).finally(async () => {
      set((st) => { const b = { ...st.building }; if (b[id] === buildJob) delete b[id]; return { building: b }; });
      if (dead) return;
      setBusy(null);
      try { await loadDashboard(id); putProject(await call("project.get", { project: project.path })); } catch (e) { handleError(e); }
      toast(t("build.done"), "ok");
    });
    return () => { dead = true; };
  }, [buildJob, id]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!stored) return <div className="bd rowfull"><Skeleton lines={5} /></div>;
  const d: Dashboard = stored;
  // правки строятся поверх последнего введённого, а не последнего прочитанного: черновик живёт, пока есть несохранённое
  const dkey = `dash:${project.path}:${d.id}`;
  const base = draftOf(d);
  const latest = (): Draft => draftOf(getState().dashboards[d.id] ?? d);
  const draft = drafts.get(dkey, base);
  const tilesDraft = local ?? draft.tiles;
  // расчёт берётся из временного вида (отбор, провал), расположение и вид плитки — из черновика
  // Из черновика берём только то, что правит человек (место, название, вид, сравнение, текст, список игнорируемых параметров).
  // Всё посчитанное (результат, состояние, устарело, сравнение, фильтры плитки, ошибка) — из последнего ответа службы, поверх него временный вид.
  const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const changedParams = new Set(draft.params.filter((p) => !sameJson(p.value, d.params.find((q) => q.name === p.name)?.value)).map((p) => p.name));
  const changedFilters = new Set(draft.filters.filter((f) => !sameJson(f, (d.filters ?? []).find((q) => q.id === f.id)) ).map((f) => f.id));
  for (const f of d.filters ?? []) if (!draft.filters.some((q) => q.id === f.id)) changedFilters.add(f.id); // убранный фильтр тоже меняет числа
  const touched = drafts.has(dkey);
  const tiles = tilesDraft.map((x) => {
    const st = d.tiles.find((q) => q.id === x.id);
    const calc = liveD?.tiles.find((q) => q.id === x.id) ?? st;
    if (!calc) return x; // плитка ещё не сохранена: показываем то, с чем её добавили
    const text = x.kind === "title" || x.kind === "text";
    // посчитанное устарело, пока в черновике другой период, фильтр или сравнение, ещё не подтверждённые службой; плитки, на которые это не действует, не трогаем
    const byParam = !text && !!st && [...changedParams].some((n) => !x.ignores.includes(n));
    const byFilter = !text && !!st && [...changedFilters].some((id) => st.filters?.find((q) => q.id === id)?.applied !== false);
    const byCompare = !text && !!st && !sameJson(x.compare ?? null, st.compare ?? null);
    return { ...calc, at: x.at, title: x.title, view: x.view, compare: x.compare, text: x.text, kind: x.kind, page: x.page, main: x.main, ignores: x.ignores, params: x.params, chart: touched ? x.chart : calc.chart, stale: calc.stale || byParam || byFilter || byCompare };
  });
  if (!computed.current || computed.current.at !== d.refreshedAt) computed.current = { at: d.refreshedAt, params: d.params };
  const dparams = draft.params;
  const dfilters = draft.filters;
  const pages = draft.pages ?? [];
  const pageId = pages.length ? (pages.some((p) => p.id === page) ? page! : pages[0]!.id) : undefined;
  const onPage = <T extends Tile>(list: T[]): T[] => tilesOn(list, pages, pageId);

  /** Правка черновика функцией от текущего черновика и отправка в очередь. Промежуточный период «конец раньше начала» не отправляется. */
  const commit = (fn: (cur: Draft) => Draft): Draft => {
    // вызов мог прийти позже, чем дашборд изменился (ответ расчёта, «Отменить»): основа — последнее сохранённое, а не то, что было при отрисовке
    const next = drafts.edit<Draft>(dkey, latest(), (cur) => ({ ...fn(cur), known: [...new Set([...(cur.known ?? []), ...cur.tiles.map((x) => x.id)])] }));
    if (periodInvalid(next.params)) return next;
    const key = dashboardKey(project.path, d.id);
    void saves.run(key, "dash", async () => {
      const last = drafts.get(dkey, next), now = periodInvalid(last.params) ? next : last; // пока ждали очереди, черновик мог пополниться новой плиткой
      await call("dashboard.save", { project: project.path, dashboard: d.id, tiles: now.tiles.map(toSave), params: now.params, filters: now.filters, pages: now.pages, layout: 2, known: now.known });
      if (saves.pending(key) <= 1) { await loadDashboard(d.id); putProject(await call("project.get", { project: project.path })); drafts.clearIf(dkey, now); } // новее есть: старый ответ не показываем
    }, t("save.tiles")).catch((e) => { handleError(e); drafts.clear(dkey); setLocal(null); saves.clear(key, "dash"); }); // окно вернулось к сохранённому: признак снят
    return next;
  };
  /** Перестановка действует внутри страницы движимой плитки; settle убирает пустые строки. */
  const place = (all: Tile[], movedId: string, at: Tile["at"], settle = false): Tile[] => {
    const mine = onPage(all), rest = all.filter((x) => !mine.includes(x));
    const next = placeOn(mine, movedId, at);
    return [...rest, ...(settle ? tidy(next) : next)];
  };
  const placeOn = (list: Tile[], movedId: string, at: Tile["at"]): Tile[] => {
    const placed = resolve(list.map((x) => ({ id: x.id, ...(x.id === movedId ? clampBox(at) : x.at) })), movedId);
    return list.map((x) => { const p = placed.find((q) => q.id === x.id)!; return { ...x, at: { x: p.x, y: p.y, w: p.w, h: p.h } }; });
  };
  const onDown = (e: React.PointerEvent, tile: Tile, mode: "move" | "size") => {
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    drag.current = { id: tile.id, mode, sx: e.clientX, sy: e.clientY, at: tile.at };
  };
  const onMove = (e: React.PointerEvent) => {
    const dg = drag.current;
    if (!dg || !grid.current) return;
    const w = grid.current.clientWidth, colW = (w - GAP * (COLS - 1)) / COLS;
    const dx = Math.round((e.clientX - dg.sx) / (colW + GAP)), dy = Math.round((e.clientY - dg.sy) / (ROW + GAP));
    const at = dg.mode === "move" ? { ...dg.at, x: dg.at.x + dx, y: dg.at.y + dy } : { ...dg.at, w: dg.at.w + dx, h: dg.at.h + dy };
    setLocal(place(draft.tiles, dg.id, at));
  };
  const onUp = () => {
    if (drag.current && local) { const moved = local; commit((cur) => ({ ...cur, tiles: place(cur.tiles, drag.current!.id, moved.find((x) => x.id === drag.current!.id)!.at, true) })); }
    drag.current = null;
  };
  const onKey = (e: React.KeyboardEvent, tile: Tile) => {
    const k = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[e.key];
    if (!k) return;
    e.preventDefault();
    // положение берётся из текущего черновика: две быстрые передвижки подряд складываются, а не затирают друг друга
    const next = commit((cur) => {
      const at0 = cur.tiles.find((x) => x.id === tile.id)?.at ?? tile.at;
      const at = e.shiftKey ? { ...at0, w: at0.w + k[0]!, h: at0.h + k[1]! } : { ...at0, x: at0.x + k[0]!, y: at0.y + k[1]! };
      return { ...cur, tiles: place(cur.tiles, tile.id, at) };
    });
    const p = next.tiles.find((x) => x.id === tile.id)!.at;
    setMsg(e.shiftKey ? t("dash.sized", { w: p.w, h: p.h }) : t("dash.moved", { x: p.x + 1, y: p.y + 1 }));
  };
  /** Возврат удалённого. Ничего не меняли — раскладка ровно прежняя; меняли — добавляется только удалённое, остальное остаётся. */
  const restore = (was: Draft, after: Draft, ids: string[], pid?: string) => ({ label: t("common.undo5"), run: () => {
    let to: string | undefined = pid;
    commit((cur) => {
      if (sameJson(cur.tiles.map((x) => [x.id, x.at, x.page]), after.tiles.map((x) => [x.id, x.at, x.page])) && sameJson(cur.pages, after.pages)) return { ...cur, tiles: was.tiles.map((x) => (ids.includes(x.id) ? x : { ...(cur.tiles.find((q) => q.id === x.id) ?? x), at: x.at, page: x.page })), pages: was.pages };
      const r = putBack(cur, was, ids, pid); to = r.page;
      const home = r.back.length ? tilesOn(r.tiles, r.pages, r.tiles.find((x) => x.id === r.back[0])!.page) : [];
      const fixed = !pid && r.back.length ? placeOn(home, r.back[0]!, r.tiles.find((x) => x.id === r.back[0])!.at) : home;
      return { ...cur, pages: r.pages, tiles: r.tiles.map((x) => fixed.find((q) => q.id === x.id) ?? x) };
    });
    if (pid) setPage(to ?? null);
  } });
  const settled = (list: Tile[]) => { const mine = onPage(list); return [...list.filter((x) => !mine.includes(x)), ...tidy(mine)]; };
  const remove = (tile: Tile) => {
    if (sel === tile.id) setSel(null);
    const was = drafts.get(dkey, base);
    const after = commit((cur) => ({ ...cur, tiles: settled(cur.tiles.filter((x) => x.id !== tile.id)) }));
    toast(t("tile.removed", { title: tile.title }), "info", restore(was, after, [tile.id]));
  };
  const copyTile = (tile: Tile) => {
    const nid = newId("t", draft.tiles.map((x) => x.id));
    void commit((cur) => ({ ...cur, tiles: [...cur.tiles, { ...tile, id: nid, main: false, at: { ...tile.at, ...firstFree(onPage(cur.tiles).map((x) => x.at), tile.at.w, tile.at.h) } }] }));
    setSel(nid);
  };
  const pageOps: PageOps = {
    add: () => { let to = ""; void commit((cur) => { const r = addPage(cur, t("page.n", { n: 1 }), t("page.n", { n: Math.max(2, cur.pages.length + 1) })); to = r.page; return { ...cur, tiles: r.tiles, pages: r.pages }; }); setSel(null); setPage(to); },
    rename: (pid, title) => void commit((cur) => ({ ...cur, ...renamePage(cur, pid, title) })),
    move: (pid, by) => void commit((cur) => ({ ...cur, ...movePage(cur, pid, by) })),
    copy: (pid) => { let to = ""; void commit((cur) => { const r = copyPage(cur, pid, t("page.copyName", { title: cur.pages.find((p) => p.id === pid)?.title ?? "" })); to = r.page; return { ...cur, tiles: r.tiles, pages: r.pages }; }); setSel(null); setPage(to); },
    remove: (pid) => {
      const was = drafts.get(dkey, base), title = was.pages.find((p) => p.id === pid)?.title ?? "";
      const ids = tilesOn(was.tiles, was.pages, pid).map((x) => x.id);
      const after = commit((cur) => ({ ...cur, ...removePage(cur, pid) })); setSel(null); setPage(null);
      toast(t("page.removed", { title }), "info", restore(was, after, ids, pid));
    },
  };
  /** Сборка плитки службой: выбор, вид или запрос. Быстрые нажатия складываются в очередь, действует последнее. */
  const makeTile = (p: { tile?: string; pick?: TilePick; sql?: string; source?: string; title?: string; type?: Tile["chart"]["type"] }) => {
    const mine = ++seq.current, key = dashboardKey(project.path, d.id);
    if (p.tile && p.pick) setWish({ tile: p.tile, pick: p.pick });
    setNote(null);
    void saves.run(key, `tile${mine}`, async () => {
      if (mine !== seq.current && p.tile) return; // уже выбрали другое
      const r = await call("dashboard.tile", { project: project.path, dashboard: d.id, ...p, ...(p.tile || !pageId ? {} : { page: pageId }) });
      const made = (await loadDashboard(d.id));
      if (saves.pending(key) <= 1) drafts.clear(dkey);
      else if (made && drafts.has(dkey)) {
        // за это время человек уже что-то менял: его правки остаются, а собранная плитка и её период попадают в тот же черновик, иначе следующее сохранение стёрло бы их
        const x = made.tiles.find((q) => q.id === r.tile);
        if (x) drafts.edit<Draft>(dkey, latest(), (cur) => ({ ...cur, params: [...cur.params, ...made.params.filter((q) => !cur.params.some((w) => w.name === q.name))],
          tiles: cur.tiles.some((q) => q.id === x.id) ? cur.tiles.map((q) => (q.id === x.id ? { ...x, at: q.at, main: q.main, page: q.page } : q)) : [...cur.tiles, x] }));
      }
      putProject(await call("project.get", { project: project.path }));
      if (!p.tile) setSel(r.tile);
      if (mine === seq.current) { setWish(null); if (r.note) setNote({ tile: r.tile, text: t("tb.auto", { from: t(`chart.${r.note.from}` as never), to: t(`chart.${r.note.to}` as never), why: t(`kind.${r.note.why}` as never) }) }); }
      if (r.calc) void calcTile(project.path, d.id, r.tile).then(async () => {
        if (p.tile || !p.sql) return;
        // новый свой запрос вернул одно число: показываем числом в малой плитке, а не таблицей из одной клетки
        const x = (await loadDashboard(d.id))?.tiles.find((q) => q.id === r.tile), cols = x?.result?.columns ?? [];
        if (!x || x.view || x.result?.rows !== 1 || cols.length !== 1 || !isNumericType(cols[0]!.type)) return;
        const view = { type: "number" as const, y: [cols[0]!.name] };
        void commit((cur) => ({ ...cur, tiles: place(cur.tiles.map((q) => (q.id === x.id ? { ...q, view, chart: view } : q)), x.id, { ...x.at, w: 3, h: 2 }, true) }));
      });
    }, t("save.tiles")).catch((e) => { setWish(null); handleError(e); saves.clear(key, `tile${mine}`); });
  };
  const onTable = async (source: string, table: string) => {
    const old = retable; setAdd(null); setRetable(null);
    setBusy({ text: "", done: 0, total: null });
    try { makeTile({ ...(old ? { tile: old } : {}), pick: firstPick(await tableOptions(project.path, source, table)) }); } catch (e) { handleError(e); }
    setBusy(null);
  };
  const patchTile = (tid: string, patch: Partial<Tile>) => { void commit((cur) => ({ ...cur, tiles: cur.tiles.map((x) => (x.id === tid ? { ...x, ...patch } : x)) })); if ("compare" in patch) scheduleAuto(); };
  const addTile = (a: Analysis, stepId: string) => {
    const s = a.steps.find((x) => x.id === stepId)!;
    const nt: Tile = { id: `t${Date.now()}`, stepId, analysisId: a.id, title: s.title, at: { ...firstFree(onPage(tiles).map((x) => x.at), 6, 4), w: 6, h: 4 }, ...(pageId ? { page: pageId } : {}), params: {}, ignores: [], chart: s.chart ?? { type: "table", y: [] }, result: s.result, state: s.state, stale: s.stale, preview: [] };
    setAdd(null);
    void commit((cur) => ({ ...cur, tiles: [...cur.tiles, nt] }));
    void saves.idle(dashboardKey(project.path, d.id)).then(() => calcTile(project.path, d.id, nt.id));
  };
  const addText = (kind: "title" | "text") => {
    const nt: Tile = { id: `t${Date.now()}`, kind, stepId: "", analysisId: "", title: kind === "title" ? t("ed.tile.titleName") : t("ed.tile.textName"), text: kind === "title" ? t("ed.tile.titleDefault") : t("ed.tile.textDefault"), at: { ...firstFree(onPage(tiles).map((x) => x.at), kind === "title" ? 12 : 6, kind === "title" ? 1 : 2), w: kind === "title" ? 12 : 6, h: kind === "title" ? 1 : 2 }, ...(pageId ? { page: pageId } : {}), params: {}, ignores: [], chart: { type: "table", y: [] }, result: null, state: "clean", stale: false, preview: [] };
    setAdd(null);
    void commit((cur) => ({ ...cur, tiles: [...cur.tiles, nt] }));
    setSel(nt.id);
  };
  const refresh = async () => {
    const pp = periodProblem(dparams); if (pp) { toast(t(pp.kind === "missing" ? "params.setPeriod" : "params.fixPeriod"), "error"); return; } // конец раньше начала: ждём верного периода
    const dk = dashboardKey(project.path, d.id);
    await saves.idle(dk);
    if (saves.failures(dk, isBlocking).length) { toast(t("save.failed"), "error"); return; }
    setBusy({ text: "", done: 0, total: tiles.length });
    refreshing.current = true; // временный вид ждёт свежих данных, а не считается по прежним
    try {
      const { job } = await call("dashboard.refresh", { project: project.path, dashboard: d.id });
      await waitJob(job);
      toast(t("dash.refreshed"), "ok");
    } catch (e) { handleError(e); }
    refreshing.current = false;
    setBusy(null);
    setRefreshed((n) => n + 1);
    await loadDashboard(d.id);
    putProject(await call("project.get", { project: project.path }));
  };
  refreshRef.current = refresh;
  /** Один механизм для периода, быстрого периода, фильтров и сравнения: после короткой паузы плитки считаются сами, последний выбор побеждает. */
  const scheduleAuto = () => {
    if (autoTimer.current) clearTimeout(autoTimer.current);
    autoTimer.current = setTimeout(() => {
      const cur = drafts.get(dkey, base);
      if (periodInvalid(cur.params)) return; // неверный период не считаем: ждём, пока человек его исправит
      void refreshRef.current();
    }, 900);
  };
  const changeParams = (fn: (cur: Param[]) => Param[]) => { const next = commit((cur) => ({ ...cur, params: fn(cur.params) })); if (!periodInvalid(next.params)) scheduleAuto(); };
  const changeFilters = (fn: (cur: DashFilter[]) => DashFilter[]) => { void commit((cur) => ({ ...cur, filters: fn(cur.filters) })); scheduleAuto(); };
  const errs = tiles.filter((x) => x.error).length;

  // --- отбор щелчком, провал, строки ---
  const togglePick = (tile: Tile, pt: Point) => {
    if (pt.row < 0) return; // «Прочее»: строки в результате нет, отбирать нечем
    setPicks((cur) => {
      const same = cur.find((p) => p.tile === tile.id && p.column === pt.xColumn && p.value === pt.xValue);
      const rest = cur.filter((p) => p.tile !== tile.id);
      return same ? rest : [...rest, { tile: tile.id, column: pt.xColumn, value: pt.xValue }];
    });
  };
  const stepOf = (tile: Tile, col: string) => tile.result?.columns.find((c) => c.name === col)?.dateStep;
  const drillInto = (tile: Tile, pt: Point) => {
    const step = stepOf(tile, pt.xColumn), g = nextGrain(step);
    if (!step || !g || typeof pt.xValue !== "string") return;
    const start = pt.xValue.slice(0, 10);
    const end = addDays(lastDay(start, step), 1);
    setDrill((cur) => ({ ...cur, [tile.id]: [...(cur[tile.id] ?? []), { grain: g, start, end }] }));
  };
  const pointActions = (tile: Tile, pt: Point): PointAction[] => {
    const picked = picks.some((p) => p.tile === tile.id && p.column === pt.xColumn && p.value === pt.xValue);
    const step = stepOf(tile, pt.xColumn), g = nextGrain(step);
    const other = pt.row < 0;
    const res = tile.result;
    return [
      { label: picked ? t("ed.pick.undo") : t("ed.pick.do"), run: () => togglePick(tile, pt), disabled: other, hint: other ? t("ed.pick.other") : undefined },
      ...(step ? [{ label: g ? t("ed.drill.do", { grain: t(`ed.grain.${g}` as never) }) : t("ed.drill.none"), run: () => drillInto(tile, pt), disabled: !g || typeof pt.xValue !== "string" }] : []),
      { label: t("ed.rows.show"), run: () => res && setRowsFor({ tile, ref: res.ref, column: pt.column, row: pt.row, title: `${pt.label || pt.column}` }), disabled: other || !res, hint: other ? t("ed.rows.other") : undefined },
      { label: t("passport.open"), run: () => res && openPassport({ ref: res.ref, column: pt.column, row: pt.row }), disabled: other || !res },
    ];
  };
  const pointApi = (tile: Tile) => ({
    onPoint: (pt: Point) => togglePick(tile, pt),
    onMenu: (pt: Point) => { opener.current = document.activeElement as HTMLElement; setCtx({ tile, pt: { ...pt, at: pt.at ?? { x: 200, y: 200 } } }); },
    picked: picks.find((p) => p.tile === tile.id) ? { column: picks.find((p) => p.tile === tile.id)!.column, value: picks.find((p) => p.tile === tile.id)!.value } : null,
  });

  const gridTiles = onPage(tiles);
  const dataUntil = d.dataUntil ?? latestDataUntil(project.sources);
  /** Показать плитку из разговора: её страница, затем сама плитка в середине. */
  const reveal = (tid: string) => {
    const x = tiles.find((q) => q.id === tid);
    if (!x) return;
    if (pages.length) setPage(x.page && pages.some((p) => p.id === x.page) ? x.page : pages[0]!.id);
    setTimeout(() => { const el = document.querySelector<HTMLElement>(`section[data-tile="${CSS.escape(tid)}"]`); el?.scrollIntoView({ block: "center" }); el?.classList.add("flash"); setTimeout(() => el?.classList.remove("flash"), 1300); }, 60);
  };
  const selTile = !present && sel ? tiles.find((x) => x.id === sel) ?? null : null;
  const editable = !present;
  const addItems = [
    { icon: "dash", label: t("add.build"), hint: t("add.build.hint"), run: () => setAdd("table") },
    { icon: "rowsi", label: t("add.step"), hint: t("add.step.hint"), run: () => setAdd("step") },
    { icon: "code", label: t("add.sql"), hint: t("add.sql.hint"), run: () => setAdd("sql") },
    { icon: "edit", label: t("add.text"), hint: t("add.text.hint"), run: () => addText("text") },
  ];

  const head = (
    <div className="top">
      <h1>{d.title}</h1>
      {tiles.some((x) => x.result || x.error || x.stale) && <StateChips state={d.state} stale={tiles.some((x) => x.stale)} />}
      <div className="row wrap tright">
      {dparams.some((p) => periodBeyondData(p.value, d.dataUntil)) && <span className="stat" style={{ color: "var(--warn)" }} role="note"><Dot state="warning" />{t("params.dataOnlyUntil", { date: formatDate(d.dataUntil!, lang) })}</span>}
      <FilterBar variant="button" onAdded={setNewFilter} project={project.path} dashboard={d.id} filters={dfilters} onChange={changeFilters} canEdit={!present} editing={false} />
      <ParamMenu params={dparams} dataUntil={dataUntil} onChange={changeParams} project={project.path} remember />
      <span className="mut sm rf">{d.refreshedAt ? t("dash.refreshedAt", { date: fmtTime(d.refreshedAt) }) : ""}</span>
      <button className="btn" aria-label={t("analysis.export")} onClick={() => (tiles.some((x) => x.state === "blocked" && x.result) ? setExportAsk(true) : go({ name: "export", what: { dashboard: d.id } }))}><Icon n="down" /><span className="lbl">{t("analysis.export")}</span></button>
      <button className="btn" aria-label={busy ? t("dash.refreshing") : t("dash.refresh")} title={d.refreshedAt ? t("dash.refreshedAt", { date: fmtTime(d.refreshedAt) }) : undefined} disabled={!!busy || tiles.length === 0} onClick={() => void refresh()}><Icon n="stale" cls={busy ? "spin" : ""} /><span className="lbl">{busy ? t("dash.refreshing") : t("dash.refresh")}</span></button>
      {!blank && <button className="btn" aria-pressed={talkOn && !selTile} aria-label={asks ? `${t("dc.btn")}: ${boardCount(live1)}` : t("dc.btn")} title={asks ? boardCount(live1) : t("dc.btn.hint")} onClick={() => { const on = !(talkOn && !selTile && !passOpen); setSel(null); set({ passport: null }); setTalk(on); }}><Icon n={live1?.status === "running" ? "run" : "chat"} cls={live1?.status === "running" ? "spin" : ""} /><span className="lbl">{t("dc.btn")}</span>{asks && <b className="cnt">!</b>}</button>}
      <button className="btn ib-only" ref={presentBtn} aria-label={t("ed.present")} onClick={() => { setSel(null); setPresent(true); }} title={`${t("ed.present")}: ${t("ed.present.hint")}`}><Icon n="show" /></button>
      <AddMenu items={[...addItems, { icon: "edit", label: t("ed.tile.addTitle"), hint: "", run: () => addText("title") }, { icon: "plus", label: t("page.add"), hint: "", run: pageOps.add },
        ...(dparams.some((p) => p.type === "date_range") ? [] : [{ icon: "cal", label: t("dash.addPeriod"), hint: "", run: () => changeParams((cur) => [...cur, { name: "period", type: "date_range", value: defaultPeriod(d.dataUntil ?? latestDataUntil(project.sources)) ?? { start: "", end: "" } }]) }])]} />
      <MoreMenu items={menu.items({ kind: "dashboard", id: d.id, title: d.title })} />
      </div>
    </div>
  );
  const tileBody = (x: Tile, o: { h: number; compact: boolean; maxRows: number }) => {
    const ns: State | "stale" = x.error ? "blocked" : x.stale && x.state !== "blocked" ? "stale" : x.state;
    const sp = spanOf(computed.current?.params ?? d.params, d.dataUntil);
    if (isText(x)) return <TextTile tile={x} edit={editable && sel === x.id} onText={(text) => patchTile(x.id, { text })} />;
    if (x.error) return <ErrorBox error={x.error} onRetry={() => void refresh()} />;
    if (x.result && (x.chart.type === "table" || x.chart.type === "number") && isBigRow(x)) return <BigNumbers tile={x} />;
    if (x.result && x.chart.type === "table") return <TilePreview tile={x} max={o.maxRows} />;
    if (x.result) {
      const completeRows = x.preview.length >= x.result.rows && !x.result.truncated ? x.preview : undefined; // предварительные строки годятся, только если это весь результат: порядок и предел считаются по всем
      const ptApi = pointApi(x);
      return <ChartView chart={x.chart} result={x.result} project={project.path} state={ns === "stale" ? "stale" : x.state} rows={completeRows} height={o.h} compact={o.compact} maxRows={o.maxRows} span={sp} hero={!!x.main} point={isPickable(x) ? ptApi : undefined} compare={x.comparison ?? undefined} />;
    }
    return buildJob || calcTiles[x.id] || live1?.status === "running" ? <div aria-busy="true"><span className="sr">{t(buildJob ? "build.working" : "ed.tile.calc")}</span><Skeleton lines={3} /></div> : <p className="mut sm">{t("dash.tile.noResult")}</p>;
  };
  const isPickable = (x: Tile) => !!x.result && !["number", "table", "heat", "pivot"].includes(x.chart.type);
  const crumbs = (x: Tile) => {
    const stack = drill[x.id] ?? [];
    if (!stack.length) return null;
    return (
      <nav className="crumbs" aria-label={t("ed.drill.nav")}>
        <button className="ib" aria-label={t("ed.drill.back")} title={t("ed.drill.back")} onClick={() => setDrill((cur) => ({ ...cur, [x.id]: stack.slice(0, -1) }))}><Icon n="undo" /></button>
        <button onClick={() => setDrill((cur) => ({ ...cur, [x.id]: [] }))}>{t("ed.drill.all")}</button>
        {stack.map((e, i) => (<span key={i}>›<button aria-current={i === stack.length - 1 ? "step" : undefined} onClick={() => setDrill((cur) => ({ ...cur, [x.id]: stack.slice(0, i + 1) }))}>{formatDateValue(e.start, "date", parentStep(e.grain), lang)}</button></span>))}
      </nav>
    );
  };
  const notes = (x: Tile) => {
    const na = (x.filters ?? []).filter((f) => !f.applied);
    const ap = (x.filters ?? []).filter((f) => f.applied);
    return (
      <>
        {na.map((f) => <span key={f.id + (f.reason ?? "")} className="fnote" title={f.reason}><Icon n="filt" />{t("ed.filter.notApplied", { reason: f.reason ?? "" })}</span>)}
        {ap.length > 0 && !na.length && <span className="mut sm fapp"><Icon n="filt" />{tp("ed.filter.appliedN", ap.length)}</span>}
        {x.stale && x.result && <StaleNote stale reason={x.staleReason} />}
      </>
    );
  };
  const pickBar = picks.length > 0 && (
    <div className="pickbar" role="status">
      <Icon n="filt" /><span>{t("ed.pick.bar")}: {picks.map((p) => `${p.column} = ${p.value == null ? "—" : formatCell(p.value, typeof p.value === "number" ? "integer" : "text", lang)}`).join("; ")}</span>
      <button className="btn sm" onClick={() => setPicks([])}>{t("ed.pick.reset")}</button>
    </div>
  );
  const fullTile = full ? tiles.find((x) => x.id === full) : null;
  const cfg = selTile && !isText(selTile) ? {
    tile: selTile, heading: selTile.title, chart: selTile.chart, columns: selTile.result?.columns ?? [], seriesValues: seriesValues(selTile), sample: sampleOf(selTile),
    canReset: !!selTile.view && !selTile.pick, onReset: () => patchTile(selTile.id, { view: null }), onChange: (c: Tile["chart"]) => patchTile(selTile.id, { view: c, chart: c }), project: project.path,
    compare: selTile.compare ?? null, onCompare: (c: Tile["compare"]) => patchTile(selTile.id, { compare: c ?? null }), compareWhy: compareWhy(selTile, dparams) } : null;
  const aside = selTile && cfg ? (
    <TileBuilder key={selTile.id} project={project.path} tile={selTile} pick={wish?.tile === selTile.id ? wish.pick : selTile.pick} note={note?.tile === selTile.id ? note.text : null}
      chat={<DashChat bare dash={d.id} tiles={tiles} tile={selTile} onShow={reveal} onDropTile={() => { setSel(null); setTalk(true); }} />}
      data={selTile.pick ? null : <TilePanel part="data" {...cfg} />} look={<TilePanel part="look" {...cfg} />}
      onPick={(pick) => makeTile({ tile: selTile.id, pick })} onTable={() => { setRetable(selTile.id); setAdd("table"); }}
      onType={(k) => { if (selTile.pick) makeTile({ tile: selTile.id, type: k }); else { const c = localType(selTile, k); patchTile(selTile.id, { view: c, chart: c }); } }}
      onSql={(sql) => makeTile({ tile: selTile.id, sql })} onPatch={(p) => patchTile(selTile.id, p)}
      onSize={(w, h) => void commit((cur) => ({ ...cur, tiles: place(cur.tiles, selTile.id, { ...cur.tiles.find((x) => x.id === selTile.id)!.at, w, h }, true) }))}
      onCopy={() => copyTile(selTile)} onRemove={() => remove(selTile)} onOpen={() => go({ name: "analysis", id: selTile.analysisId, step: selTile.stepId })} onClose={() => setSel(null)} />
  ) : selTile ? <TextHelp tile={selTile} onClose={() => setSel(null)} /> : undefined;
  return (
    <>
    {menu.dialogs}
    <Frame head={head} aside={aside} asideKey="cfg" talk={!aside && talk && !blank && !present ? <DashChat dash={d.id} tiles={tiles} onShow={reveal} onClose={() => setTalk(false)} /> : undefined}>
    <div className={`ap canvas ${present ? "presenting" : ""}`}>
      {present && <div className="pres-bar"><b>{d.title}</b><span className="grow" /><span className="mut sm">{t("ed.present.period", { period: dparams.filter((p) => p.type === "date_range").map((p) => paramText(p, lang)).join("; ") })}</span><button className="btn sm" autoFocus onClick={() => { setPresent(false); queueMicrotask(() => presentBtn.current?.focus()); }}><Icon n="fsx" />{t("ed.present.exit")}</button></div>}
      <DashProgress active={!!busy} />
      {pages.length > 0 && <PageBar pages={pages} page={pageId!} onPage={(p) => { setPage(p); setSel(null); }} ops={editable ? pageOps : null} />}
      <FilterBar project={project.path} dashboard={d.id} filters={dfilters} onChange={changeFilters} canEdit={!present} editing={false} autoOpen={newFilter} />
      {pickBar}
      <DashCaveat ids={tiles.filter((x) => x.state === "warning" || x.state === "not_checked").map((x) => x.question).filter((q): q is string => !!q)} />
      {errs > 0 && <div className="note blocked" role="status"><Icon n="blocked" /><p className="grow">{tp("dash.errors", errs)}</p></div>}
      <span className="sr" role="status" aria-live="polite">{msg}</span>
      {gridTiles.length === 0 ? (
        <div className="add0"><h2>{t(blank && configured ? "dc.empty" : "add.empty")}</h2>{blank && editable && configured && <DashStart dash={d.id} onSent={() => setTalk(true)} />}{blank && editable && configured && <p className="mut sm">{t("dc.byHand")}</p>}{editable && <div className="add0-l">{addItems.map((i) => <button key={i.label} onClick={i.run}><Icon n={i.icon} /><b>{i.label}</b><span className="mut sm">{i.hint}</span></button>)}</div>}{blank && editable && !configured && <DashModelNeeded />}</div>
      ) : (
        <div className="grid" ref={grid} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}>
          {gridTiles.map((x) => {
            const old = x.stale || !!x.error;
            const tileH = x.at.h * ROW + (x.at.h - 1) * GAP, bodyH = Math.max(50, tileH - 36 - (drill[x.id]?.length ? 26 : 0)), maxRows = Math.max(8, Math.floor(bodyH / 24)); // до восьми столбиков показываем всегда, плитка прокручивается
            const ns: State | "stale" = x.error ? "blocked" : x.stale && x.state !== "blocked" ? "stale" : x.state;
            const text = isText(x);
            return (
              <section key={x.id} data-tile={x.id} className={`tile ${sel === x.id ? "sel" : ""} ${drag.current?.id === x.id ? "mv" : ""} ${x.kind === "title" ? "ttl" : ""} ${x.main ? "main" : ""} ${isNumberTile(x) || (x.chart.type === "number" && x.result?.rows === 1) ? "kpi" : ""}`} aria-label={x.title}
                aria-current={sel === x.id ? "true" : undefined}
                style={{ gridColumn: `${x.at.x + 1} / span ${x.at.w}`, gridRow: `${x.at.y + 1} / span ${x.at.h}` }}
                onDoubleClick={editable && text ? () => setSel(x.id) : undefined}>
                {(
                  <header>
                    {editable && <button className="ib tl" style={{ cursor: "grab", touchAction: "none" }} aria-label={t("dash.move", { title: x.title })} title={t("dash.move.hint")} onPointerDown={(e) => onDown(e, x, "move")} onKeyDown={(e) => onKey(e, x)}><Icon n="grip" /></button>}
                    <div style={{ flex: 1, minWidth: 0 }}>
                      {!text && <h2 title={x.title}>{x.title}</h2>}
                      {x.ignores.length > 0 && <span className="mut sm" title={t("dash.ignores.hint")}>{t("dash.ignores", { names: x.ignores.map((n) => paramLabel(d.params.find((q) => q.name === n) ?? { name: n })).join(", ") })}</span>}
                    </div>
                    {!text && <Dot state={ns} />}
                    {editable && <button className="ib tl" aria-label={t("tb.edit", { title: x.title })} title={t("tb.edit", { title: x.title })} aria-pressed={sel === x.id && !passOpen} onClick={() => { setSel(sel === x.id && !passOpen ? null : x.id); if (passOpen) set({ passport: null }); showPanel("R"); }}><Icon n="edit" /></button>}
                    {!text && x.result && <button className="ib tl" aria-label={t("ed.full.open", { title: x.title })} title={t("ed.full.open", { title: x.title })} onClick={(e) => { opener.current = e.currentTarget; setFull(x.id); }}><Icon n="fs" /></button>}
                    <MoreMenu items={[
                      ...(editable ? [{ label: t("tb.edit", { title: x.title }), run: () => setSel(x.id) }, { label: t("tb.copy"), run: () => copyTile(x) }] : []),
                      ...(!text && x.result ? [{ label: t("ed.full.open", { title: x.title }), run: () => { opener.current = document.activeElement as HTMLElement; setFull(x.id); } }, { label: t("ed.points.open"), run: () => { opener.current = document.activeElement as HTMLElement; setPointsFor(x); } }] : []),
                      ...(!text && x.result && isNumberTile(x) ? bigColumns(x).flatMap(({ c }, _i, all) => { // у чисел строки и паспорт — сразу в меню плитки
                        const of = all.length > 1 ? `: ${c.name}` : "", ref = x.result!.ref;
                        return [{ label: t("ed.rows.show") + of, run: () => { opener.current = document.activeElement as HTMLElement; setRowsFor({ tile: x, ref, column: c.name, row: 0, title: c.name }); } }, ...(all.length > 1 ? [] : [{ label: t("passport.open"), run: () => openPassport({ ref, column: c.name, row: 0 }) }])];
                      }) : []),
                      ...(!text ? [{ label: t("dash.change"), run: () => { showPanel("R"); set({ attach: { analysis: x.analysisId, step: x.stepId, title: x.title } }); go({ name: "analysis", id: x.analysisId, step: x.stepId }); } },
                        { label: t("dash.open", { title: x.title }), run: () => go({ name: "analysis", id: x.analysisId, step: x.stepId }) }] : []),
                      ...(editable ? [{ label: t("dash.remove", { title: x.title }), run: () => remove(x), danger: true, sep: true }] : []),
                    ]} label={x.title} />
                  </header>
                )}
                {crumbs(x)}
                <div className="tb" style={old ? { opacity: x.error ? 1 : 0.55 } : undefined}>
                  {tileBody(x, { h: bodyH - 22 - (!text && x.comparison ? 24 : 0), compact: true, maxRows })}
                  {!text && x.comparison && <CompareLine c={x.comparison} compact />}
                </div>
                <footer className="row wrap">{!text && notes(x)}</footer>
                {editable && <button className="rs tl" style={{ touchAction: "none" }} aria-label={t("dash.resize", { title: x.title })} onPointerDown={(e) => onDown(e, x, "size")} onKeyDown={(e) => onKey({ ...e, shiftKey: true, key: e.key, preventDefault: () => e.preventDefault() } as React.KeyboardEvent, x)}><Icon n="grip" /></button>}
              </section>
            );
          })}
        </div>
      )}
    </div>
    </Frame>
    {fullTile && (
      <div className="fulltile" role="dialog" aria-modal="true" aria-label={fullTile.title}>
        <header><h2>{fullTile.title}</h2><Dot state={fullTile.error ? "blocked" : fullTile.stale && fullTile.state !== "blocked" ? "stale" : fullTile.state} /><span className="grow" /><span className="mut sm">{dparams.filter((p) => p.type === "date_range").map((p) => paramText(p, lang)).join("; ")}</span>
          <button className="btn sm" autoFocus onClick={() => { setFull(null); queueMicrotask(() => opener.current?.focus()); }}><Icon n="fsx" />{t("ed.full.close")}</button></header>
        <div className="ft-b">
          {crumbs(fullTile)}
          {tileBody(fullTile, { h: Math.max(240, innerHeight - 200), compact: false, maxRows: 60 })}
          {fullTile.comparison && <CompareLine c={fullTile.comparison} />}
          <div className="row wrap">{notes(fullTile)}</div>
        </div>
      </div>
    )}
    {ctx && <PointMenu at={ctx.pt.at ?? { x: 200, y: 200 }} title={ctx.pt.label || ctx.pt.column} items={pointActions(ctx.tile, ctx.pt)} onClose={() => setCtx(null)} />}
    {rowsFor && <RowsDialog project={project.path} target={{ ref: rowsFor.ref, column: rowsFor.column, row: rowsFor.row }} title={`${rowsFor.tile.title}: ${rowsFor.title}`} onClose={() => setRowsFor(null)} />}
    {pointsFor && <PointsDialog project={project.path} tile={pointsFor} actions={(pt) => pointActions(pointsFor, pt)} onClose={() => { setPointsFor(null); queueMicrotask(() => opener.current?.focus()); }} />}
    {exportAsk && <DistrustDialog reason={tiles.filter((x) => x.state === "blocked" && x.result).map((x) => x.title).join(", ")} action={t("distrust.export")} onYes={() => { setExportAsk(false); go({ name: "export", what: { dashboard: d.id } }); }} onClose={() => setExportAsk(false)} />}
    {add === "step" && <AddTile project={project.path} onAdd={addTile} onClose={() => setAdd(null)} />}
    {add === "table" && <Dialog title={t("build.choose")} onClose={() => { setAdd(null); setRetable(null); }} wide footer={<button className="btn" onClick={() => { setAdd(null); setRetable(null); }}>{t("common.cancel")}</button>}><PickPanel mode="single" picked={[]} onPick={(c) => void onTable(c.source, c.name)} onClose={() => { /* окно закроет выбор */ }} /></Dialog>}
    {add === "sql" && <SqlDialog sources={project.sources.map((x) => ({ id: x.kind === "file" ? "local" : x.id, name: x.name }))} onSave={(source, sql, title) => { setAdd(null); makeTile({ source, sql, title }); }} onClose={() => setAdd(null)} />}
    </>
  );
}

const paramText = (p: Param, lang: "ru" | "en"): string => {
  const v = p.value as { start?: string; end?: string };
  return v && typeof v === "object" && !Array.isArray(v) && v.start && v.end ? `${formatDate(v.start, lang)} — ${formatDate(addDays(v.end, -1), lang)}` : "";
};

/** Названия рядов для выбора цвета: значения колонки рядов из показанных строк. */
function seriesValues(x: Tile): string[] {
  const cols = x.result?.columns ?? [];
  const sx = x.chart.series ? cols.findIndex((c) => c.name === x.chart.series) : -1;
  const xi = x.chart.x ? cols.findIndex((c) => c.name === x.chart.x) : 0;
  const i = sx >= 0 ? sx : Math.max(0, xi);
  return [...new Set(x.preview.map((r) => String(r[i] ?? "")))];
}

/** Сравнение недоступно, пока у плитки нет периода: служба скажет причину при показе, но заранее честнее предупредить. */
function compareWhy(x: Tile, params: Param[]): string | null {
  if (x.ignores.includes("period")) return t("ed.cmp.why.ignoresPeriod");
  if (!params.some((p) => p.type === "date_range")) return t("ed.cmp.why.noPeriod");
  return null;
}

/** Панель плитки: для числа подгружает шаги анализов, из которых можно взять план. */
function TilePanel({ project, tile, ...rest }: { project: string; tile: Tile } & Omit<React.ComponentProps<typeof ChartPanel>, "scope" | "planOptions">) {
  const list = useStore((s) => s.project!.analyses);
  const [all, setAll] = useState<Analysis[] | null>(null);
  const isNum = tile.chart.type === "number";
  useEffect(() => {
    if (!isNum) return;
    let dead = false;
    void Promise.all(list.map((a) => call("analysis.get", { project, analysis: a.id }))).then((r) => { if (!dead) setAll(r); }).catch(handleError);
    return () => { dead = true; };
  }, [isNum, list.length, project]); // eslint-disable-line react-hooks/exhaustive-deps
  const planOptions = all && isNum ? planSteps(all, tile.result?.columns[0]?.unit ?? null, { analysisId: tile.analysisId, stepId: tile.stepId }) : [];
  return <ChartPanel scope="tile" planOptions={planOptions} {...rest} />;
}

function TextHelp({ tile, onClose }: { tile: Tile; onClose: () => void }) {
  return (
    <div className="cfg">
      <div className="cf-h"><div className="grow"><b>{t(tile.kind === "title" ? "ed.tile.tagTitle" : "ed.tile.tagText")}</b><div className="mut sm cf-sub">{tile.title}</div></div><button className="ib" aria-label={t("ed.panel.close")} onClick={onClose}><Icon n="x" /></button></div>
      <p className="cf-scope mut sm">{t("ed.tile.humanText")}</p>
      <p className="cf-scope mut sm">{t("ed.tile.markdown")}</p>
    </div>
  );
}

/** Заголовок и текст плитки: та же безопасная разметка, что в текстовом шаге; в режиме правки — поле ввода. */
function TextTile({ tile, edit, onText }: { tile: Tile; edit: boolean; onText: (v: string) => void }) {
  const [v, setV] = useState(tile.text ?? "");
  useEffect(() => { setV(tile.text ?? ""); }, [tile.text]);
  if (edit) {
    return tile.kind === "title"
      ? <input className="inp" aria-label={t("ed.tile.text")} maxLength={200} value={v} onChange={(e) => setV(e.target.value)} onBlur={() => v.trim() && v !== tile.text && onText(v)} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} />
      : <textarea className="inp tx" aria-label={t("ed.tile.text")} value={v} onChange={(e) => setV(e.target.value)} onBlur={() => v !== tile.text && onText(v)} />;
  }
  return tile.kind === "title"
    ? <h2 className="ttl-h" aria-label={`${t("ed.tile.tagTitle")}: ${tile.text ?? ""}`}>{tile.text}</h2>
    : <div className="md human-text" role="note" aria-label={t("ed.tile.tagText")}><Markdown text={tile.text ?? ""} /></div>;
}

/** Все значения плитки списком: то же, что щелчок и правая кнопка, но с клавиатуры и экранного чтения. */
function PointsDialog({ project, tile, actions, onClose }: { project: string; tile: Tile; actions: (pt: Point) => PointAction[]; onClose: () => void }) {
  const own = useRows(project, tile.result, 60);
  const cols = tile.result!.columns;
  const lang = getLang();
  const xi = Math.max(0, tile.chart.x ? cols.findIndex((c) => c.name === tile.chart.x) : cols.findIndex((c) => !isNumericType(c.type)));
  const yi = Math.max(0, tile.chart.y[0] ? cols.findIndex((c) => c.name === tile.chart.y[0]) : cols.findIndex((c) => isNumericType(c.type)));
  const [open, setOpen] = useState<number | null>(null);
  const rows = own.rows;
  return (
    <Dialog title={t("ed.points.title", { title: tile.title })} onClose={onClose} wide footer={<button className="btn pri" onClick={onClose}>{t("ed.done")}</button>}>
      {own.err && <ErrorBox error={own.err} onRetry={own.retry} />}
      {!rows ? <Skeleton lines={4} /> : (
        <div className="rows-wrap" role="region" tabIndex={0} aria-label={t("ed.points.title", { title: tile.title })}>
          <table style={{ fontSize: 13 }}>
            <thead><tr><th>{cols[xi]?.name}</th><th className="r">{cols[yi]?.name}</th><th /></tr></thead>
            <tbody>{rows.slice(0, 60).map((r, i) => {
              const idx = own.index?.[i] ?? i;
              const pt: Point = { row: idx, column: cols[yi]!.name, xColumn: cols[xi]!.name, xValue: r[xi] ?? null, label: formatCell(r[xi] ?? null, cols[xi]!.type, lang), value: r[yi] ?? null };
              return (
                <tr key={i}>
                  <td>{formatCell(r[xi] ?? null, cols[xi]!.type, lang)}</td><td className="r num" title={formatCell(r[yi] ?? null, cols[yi]!.type, lang)}>{tidyCell(r[yi] ?? null, cols[yi]!.type, lang)}</td>
                  <td className="r"><span className="mw"><button className="btn sm" aria-haspopup="menu" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)}>{t("ed.points.actions")}</button>
                    {open === i && <div className="menu" role="menu">{actions(pt).map((a) => <button key={a.label} role="menuitem" disabled={a.disabled} onClick={() => { setOpen(null); onClose(); a.run(); }}>{a.label}</button>)}</div>}</span></td>
                </tr>);
            })}</tbody>
          </table>
        </div>
      )}
    </Dialog>
  );
}

/** Кнопка «Добавить» с четырьмя путями: собрать, взять из анализа, запрос, текст. */
function AddMenu({ items }: { items: { icon: string; label: string; hint: string; run: () => void }[] }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    (box.current?.querySelector("[role=menuitem]") as HTMLElement | null)?.focus();
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    addEventListener("pointerdown", away);
    return () => removeEventListener("pointerdown", away);
  }, [open]);
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setOpen(false); box.current?.querySelector("button")?.focus(); return; }
    const d = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0; if (!d || !open) return;
    e.preventDefault();
    const all = [...box.current!.querySelectorAll<HTMLElement>("[role=menuitem]")];
    all[(all.indexOf(document.activeElement as HTMLElement) + d + all.length) % all.length]?.focus();
  };
  return (
    <span className="mw" ref={box} onKeyDown={key}>
      <button className="btn pri" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon n="plus" />{t("add.title")}</button>
      {open && <div className="menu addm" role="menu">{items.map((i) => <button key={i.label} role="menuitem" onClick={() => { setOpen(false); i.run(); }}><Icon n={i.icon} /><span><b>{i.label}</b>{i.hint && <span className="mut sm">{i.hint}</span>}</span></button>)}</div>}
    </span>
  );
}

function SqlDialog({ sources, onSave, onClose }: { sources: { id: string; name: string }[]; onSave: (source: string, sql: string, title: string) => void; onClose: () => void }) {
  const list = sources.filter((x, i) => sources.findIndex((q) => q.id === x.id) === i);
  const [src, setSrc] = useState(list[0]?.id ?? "local"), [sql, setSql] = useState(""), [title, setTitle] = useState(t("tb.sql.new"));
  return (
    <Dialog title={t("add.sql")} onClose={onClose} wide footer={<><button className="btn" onClick={onClose}>{t("common.cancel")}</button><button className="btn pri" disabled={!sql.trim() || !title.trim()} onClick={() => onSave(src, sql, title.trim())}>{t("add.title")}</button></>}>
      <label className="fld"><span className="lb">{t("tb.title")}</span><input className="inp" maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
      {list.length > 1 && <label className="fld"><span className="lb">{t("nav.sources" as never)}</span><select className="inp" value={src} onChange={(e) => setSrc(e.target.value)}>{list.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>}
      <textarea className="inp tb-sql" autoFocus aria-label={t("tb.tab.sql")} spellCheck={false} placeholder="SELECT …" value={sql} onChange={(e) => setSql(e.target.value)} />
    </Dialog>
  );
}

/** Число для образцов формата: первое непустое значение показателя. */
function sampleOf(x: Tile): Cell | undefined {
  const cols = x.result?.columns ?? [], i = Math.max(cols.findIndex((c) => c.name === x.chart.y[0]), -1), k = i >= 0 ? i : cols.findIndex((c) => isNumericType(c.type));
  return k < 0 ? undefined : x.preview.find((r) => r[k] != null)?.[k];
}
const isNumberTile = (x: Tile): boolean => !isText(x) && (x.chart.type === "number" || x.chart.type === "table") && isBigRow(x);

/** Одна строка из одного–трёх чисел: показываем крупно, с подписями колонок (а не мелкой таблицей в высокой плитке). */
function isBigRow(tile: Tile): boolean {
  const r = tile.result;
  return !!r && r.rows === 1 && tile.preview.length === 1 && r.columns.length >= 1 && r.columns.length <= 3 && r.columns.every((c, k) => isNumericType(c.type) && tile.preview[0]![k] != null);
}
function BigNumbers({ tile }: { tile: Tile }) {
  return (
    <div className="row wrap" style={{ gap: "10px 28px", alignItems: "flex-start", padding: "6px 8px" }}>
      {bigColumns(tile).map(({ c, k }) => (
        <div key={c.name}>
          {bigColumns(tile).length > 1 && <div className="mut sm">{namer(tile.chart, tile.result!.columns)(c.name)}</div>}
          <BigValue tile={tile} c={c} k={k} big />
        </div>
      ))}
    </div>
  );
}

/** Плитка-таблица: первые строки целиком, без прокрутки, остальное счётчиком. */
export function TilePreview({ tile, max }: { tile: Tile; max: number }) {
  const cols = tile.result!.columns, lang = getLang(), label = namer(tile.chart, cols);
  const rows = tile.preview.slice(0, max), rest = tile.result!.rows - rows.length;
  return (
    <div>
      <table style={{ fontSize: 13 }}>
        <thead><tr>{cols.map((c) => <th key={c.name} className={isNumericType(c.type) ? "r" : ""} title={label(c.name) === c.name ? undefined : c.name}>{label(c.name)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>{cols.map((c, k) => isNumericType(c.type) && r[k] != null
            ? <td key={k} className="r" style={{ padding: "3px 8px" }}><button className={`n ${tile.state}`} title={formatCell(r[k]!, c.type, lang)} onClick={() => openPassport({ ref: tile.result!.ref, column: c.name, row: i })}>{tidyCell(r[k]!, c.type, lang)}<Dot state={tile.stale && tile.state !== "blocked" ? "stale" : tile.state} /></button></td>
            : <td key={k} style={{ padding: "3px 8px" }}>{formatCell(r[k] ?? null, c.type, lang)}</td>)}</tr>))}</tbody>
      </table>
      {rest > 0 && <p className="mut sm" style={{ padding: "2px 8px" }}>{t("dash.more", { n: rest })}</p>}
    </div>
  );
}

/** Одна оговорка на дашборд, сверху одной строкой: первый открытый вопрос из плиток. */
function DashCaveat({ ids }: { ids: string[] }) {
  const q = useOpenQuestion(ids[0] ?? null);
  const next = useOpenQuestion(ids[1] ?? null);
  const cur = q ?? next;
  if (!cur) return null;
  return <CaveatLine text={cur.text} finding={{ id: "dash", result: "warning", title: cur.text, message: "", fix: "", question: cur.id }} />;
}

function DashProgress({ active }: { active: boolean }) {
  const jobs = useStore((s) => s.jobs);
  if (!active) return null;
  const cur = Object.values(jobs).filter((j) => !j.finished).at(-1);
  return (
    <div className="mt" style={{ marginBottom: 16 }} aria-live="polite">
      <div className="prog" role="progressbar" aria-valuenow={cur?.total ? Math.round((cur.done / cur.total) * 100) : undefined}><i style={{ width: `${cur?.total ? (cur.done / cur.total) * 100 : 20}%` }} /></div>
      <p className="mut sm" style={{ marginTop: 8 }}>{cur?.text ?? t("dash.refreshing")}</p>
    </div>
  );
}

export type { Cell };
void incompleteSegments;

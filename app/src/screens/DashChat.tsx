import { type ReactNode, useEffect, useRef, useState } from "react";
import { call } from "../api/client";
import type { Board, BoardItem, Tile, Turn } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatDate } from "../lib/format";
import { dashboardKey, isBlocking, saves } from "../lib/queue";
import { go, handleError, loadDashboard, putProject, toast } from "../store/actions";
import { chatKey, getState, putDashTurn, set, useStore } from "../store/store";
import { KindIcon } from "../ui/KindGrid";
import { CHART_TYPES as KINDS } from "../lib/panelRules";
import { Icon } from "../ui/kit";
import { Replaced, TurnView, replacedIds } from "./Chat";
import { Composer } from "./Composer";

const NONE: Turn[] = [];
export const useDashTurns = (project: string, dash: string): Turn[] => useStore((s) => s.chats[chatKey(project, dash)] ?? NONE);
export const liveTurn = (turns: Turn[]): Turn | undefined => turns.find((x) => x.status === "running" || x.status === "waiting");
export const pendingBoard = (turn?: Turn): Board | undefined => turn?.boards?.find((b) => b.state === "proposed");

/** fresh — служба перезапускалась: показанные ходы могли прерваться, верно только записанное. */
export async function loadDashTurns(project: string, dash: string, fresh = false): Promise<void> {
  const got = await call("agent.turns", { project, dashboard: dash });
  if (fresh) { set((s) => ({ chats: { ...s.chats, [chatKey(project, dash)]: got } })); return; }
  // пока читали, ход мог уйти вперёд событием: своё, более свежее, не затираем
  set((s) => { const k = chatKey(project, dash), cur = s.chats[k] ?? []; return { chats: { ...s.chats, [k]: [...got.map((x) => cur.find((q) => q.id === x.id) ?? x), ...cur.filter((x) => !got.some((q) => q.id === x.id))] } }; });
}

/** Модель должна видеть то же, что на экране: сначала дожидаемся сохранения правок человека. */
async function saved(project: string, dash: string): Promise<boolean> {
  const key = dashboardKey(project, dash);
  await saves.idle(key);
  if (!saves.failures(key, isBlocking).length) return true;
  toast(t("save.failed"), "error");
  return false;
}

/** Отправить описание или правку словами. false — не ушло, текст надо вернуть в поле. */
export async function askDashboard(dash: string, text: string, tables: { source: string; name: string }[] = [], tile?: string, replaces?: string): Promise<boolean> {
  const project = getState().project?.path;
  if (!project || !(await saved(project, dash))) return false;
  try {
    const turn = await call("agent.start", { project, dashboard: dash, text, mode: "work", ...(replaces ? { replaces } : {}), attach: [...(tile ? [{ kind: "tile" as const, id: tile }] : []), ...tables.map((x) => ({ kind: "table" as const, id: x.name, source: x.source }))] });
    if (!(getState().chats[chatKey(project, dash)] ?? []).some((x) => x.id === turn.id)) putDashTurn(project, turn);
    return true;
  } catch (e) { handleError(e); return false; }
}

export function DashModelNeeded() {
  return <p className="dc-nomodel"><Icon n="spark" /><span className="grow">{t("dc.noModel")}</span><button className="btn" onClick={() => go({ name: "settings" })}>{t("model.connect")}</button></p>;
}

const OP_ICON: Record<BoardItem["op"], string> = { add_tile: "plus", add_text: "plus", add_page: "plus", change_tile: "edit", rename_page: "edit", move_tile: "grip", remove_tile: "trash", set_period: "cal" };

function was(i: BoardItem): string {
  const w = i.was ?? {}, lang = getLang();
  const parts: string[] = [];
  if (w.title) parts.push(`«${w.title}»`);
  if (w.type) parts.push(t(`chart.${w.type}` as never));
  if (w.detail) parts.push(w.detail);
  if (w.page) parts.push(t("dc.page", { title: w.page }));
  if (w.size) parts.push(`${w.size.w}×${w.size.h}`);
  if (w.period) parts.push(`${formatDate(w.period.start, lang)} — ${formatDate(w.period.end, lang)}`);
  return parts.join(" · ");
}
function now(i: BoardItem): string {
  const lang = getLang();
  if (i.op === "add_page") return t("dc.newPage");
  if (i.period) return `${formatDate(i.period.start, lang)} — ${formatDate(i.period.end, lang)}`;
  return [i.type && i.type !== "title" && i.type !== "text" ? t(`chart.${i.type}` as never) : "", i.detail ?? "", i.page && (i.op.startsWith("add") || i.was?.page !== undefined) ? t("dc.page", { title: i.page }) : ""].filter(Boolean).join(" · ");
}

/** Список изменений ответа. Пока он предложен, строки можно снять; на дашборде ничего ещё не изменилось. */
export function BoardView({ board, tiles, onDecide, onShow }: { board: Board; tiles: Tile[]; onDecide: (accept: boolean, skip: string[]) => Promise<void>; onShow: (tile: string) => void }) {
  const [off, setOff] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const ask = board.state === "proposed";
  const can = board.items.filter((i) => i.op !== "add_page"); // страница добавляется вместе со своими плитками
  const left = can.length ? can.filter((i) => !off.includes(i.id)).length : board.items.length;
  const go1 = async (accept: boolean) => { setBusy(true); try { await onDecide(accept, off); } finally { setBusy(false); } };
  return (
    <div className={`dc-board ${board.state}`} role="group" aria-label={t(ask ? "dc.board.ask" : `dc.board.${board.state}` as never)}>
      <h4>{!ask && <Icon n={board.state === "applied" ? "clean" : "undo"} cls={board.state === "applied" ? "clean" : ""} />}{t(ask ? "dc.board.ask" : `dc.board.${board.state}` as never)}</h4>
      <ul>
        {board.items.map((i) => {
          const live = board.state === "applied" && i.tile && i.op !== "remove_tile" && tiles.some((x) => x.id === i.tile);
          const w = was(i), n = now(i);
          const pic = i.op === "add_tile" || i.op === "change_tile" ? KINDS.find((k) => k === i.type) : undefined;
          const body = (<>{pic ? <KindIcon type={pic} /> : <Icon n={OP_ICON[i.op]} />}<span className="grow"><span className="sr">{t(`dc.op.${i.op}` as never)}: </span><b>{i.op === "set_period" ? t("param.period") : i.title}</b>{n && <span className="mut sm">{n}</span>}{w && <span className="mut sm">{t("dc.was", { was: w })}</span>}</span></>);
          return (
            <li key={i.id} className={off.includes(i.id) ? "off" : ""}>
              {ask && i.op !== "add_page" && can.length > 1 ? (
                <label title={t(`dc.op.${i.op}` as never)}><input type="checkbox" checked={!off.includes(i.id)} disabled={busy} onChange={() => setOff((c) => (c.includes(i.id) ? c.filter((x) => x !== i.id) : [...c, i.id]))} />{body}</label>
              ) : live ? <button title={t("dc.show")} onClick={() => onShow(i.tile!)}>{body}</button> : <div title={t(`dc.op.${i.op}` as never)}>{body}</div>}
            </li>
          );
        })}
      </ul>
      {ask && <div className="row wrap"><button className="btn pri" disabled={busy || left === 0} onClick={() => void go1(true)}>{t("dc.apply")}</button><button className="btn" disabled={busy} onClick={() => void go1(false)}>{t("dc.decline")}</button></div>}
      {ask && <p className="mut sm">{t("dc.board.hint")}</p>}
      {board.kept && board.kept.length > 0 && <p className="mut sm">{t("dc.kept", { names: board.kept.map((x) => `«${x}»`).join(", ") })}</p>}
    </div>
  );
}

/** Разговор на дашборде: сборка по описанию и правки словами. bare — без своего заголовка (вкладка в настройке плитки). */
export function DashChat({ dash, tiles, tile, bare, onShow, onClose, onDropTile }: { dash: string; tiles: Tile[]; tile?: Tile | null; bare?: boolean; onShow: (tile: string) => void; onClose?: () => void; onDropTile?: () => void }) {
  const project = useStore((s) => s.project)!;
  const configured = useStore((s) => s.info?.model.configured);
  const turns = useDashTurns(project.path, dash);
  const live = liveTurn(turns), ask = pendingBoard(live), gone = replacedIds(turns);
  const body = useRef<HTMLDivElement>(null);
  const [steers, setSteers] = useState<Record<string, string[]>>({});
  const [undoing, setUndoing] = useState(false);
  const sig = JSON.stringify(turns.map((x) => [x.id, x.status, x.activity.length, x.boards?.map((b) => b.state), !!x.answer, !!x.question]));
  useEffect(() => { const el = body.current; if (!el) return;
    const card = el.querySelector<HTMLElement>(".dc-board.proposed") ?? el.querySelector<HTMLElement>(".ask.wait"); // ждут человека: показать, даже если он листал выше
    if (card) el.scrollTop += card.getBoundingClientRect().top - el.getBoundingClientRect().top - 8; // список на согласование виден с начала
    else if (el.scrollHeight - el.scrollTop - el.clientHeight < 260) el.scrollTop = el.scrollHeight; }, [sig]);
  useEffect(() => { const el = body.current; if (el) el.scrollTop = el.scrollHeight; }, [turns.length]);

  const decide = async (turn: Turn, accept: boolean, skip: string[], text?: string): Promise<boolean> => {
    if (accept && !(await saved(project.path, dash))) return false;
    try { putDashTurn(project.path, await call("agent.decide", { project: project.path, turn: turn.id, accept, ...(skip.length ? { skip } : {}), ...(text ? { text } : {}) })); return true; } catch (e) { handleError(e); return false; }
  };
  const send = async (text: string, tables: { source: string; name: string }[]): Promise<boolean> => {
    if (live && ask) { const ok = await decide(live, false, [], text); if (ok) setSteers((s) => ({ ...s, [live.id]: [...(s[live.id] ?? []), text] })); return ok; }
    if (live?.status === "running") {
      try { putDashTurn(project.path, await call("agent.steer", { project: project.path, turn: live.id, text })); setSteers((s) => ({ ...s, [live.id]: [...(s[live.id] ?? []), text] })); return true; } catch (e) { handleError(e); return false; }
    }
    return askDashboard(dash, text, tables, tile?.id);
  };
  const stop = async () => { if (live) try { putDashTurn(project.path, await call("agent.stop", { project: project.path, turn: live.id })); } catch (e) { handleError(e); } };
  const undo = async (turn: Turn) => {
    if (undoing || !(await saved(project.path, dash))) return;
    setUndoing(true);
    try {
      const r = await call("agent.undo", { project: project.path, dashboard: dash, turn: turn.id });
      putDashTurn(project.path, r.turn);
      await loadDashboard(dash);
      putProject(await call("project.get", { project: project.path }));
      toast(t("dc.undone"), "ok");
    } catch (e) { handleError(e); }
    setUndoing(false);
  };
  const after = (turn: Turn): ReactNode => (<>
    {turn.boards?.map((b) => <BoardView key={b.id} board={b} tiles={tiles} onShow={onShow} onDecide={async (ok, skip) => { await decide(turn, ok, skip); }} />)}
  </>);
  const foot = (turn: Turn): ReactNode => (turn !== live && turn.boards?.some((b) => b.state === "applied")
    ? <p className="mt"><button className="btn" disabled={undoing} onClick={() => void undo(turn)}><Icon n="undo" />{t("dc.undo")}</button></p> : null);
  return (
    <>
      {!bare && <div className="ph"><span className="grow">{t("dc.title")}</span><button className="ib" aria-label={t("chat.hide")} title={t("chat.hide")} onClick={onClose}><Icon n="x" /></button></div>}
      <div className="pb" ref={body}>
        {turns.length === 0 && <div className="dc-hint"><p className="mut">{t(tile ? "dc.hint.tile" : "dc.hint")}</p></div>}
        {turns.map((x) => {
          const old = gone.has(x.id);
          const view = <TurnView key={x.id} turn={x} analysis="" project={project.path} steers={steers[x.id] ?? []} boards={after(x)} foot={foot(x)} onContinue={() => void askDashboard(dash, `${t("chat.continuePrefix")} ${x.text}`, x.tables ?? [])} onEdit={!live && !old && configured ? (text) => askDashboard(dash, text, x.tables ?? [], tile?.id, x.id) : undefined} />;
          return old ? <Replaced key={x.id} turn={x}>{view}</Replaced> : view;
        })}
      </div>
      <div className="pf">
        {configured && tile && !live && <p className="row sm dc-about"><span className="chip not_checked" title={tile.title}><Icon n="dash" /><span>{t("dc.about", { title: tile.title })}</span></span>{onDropTile && <button className="ib" aria-label={t("dc.about.drop")} title={t("dc.about.drop")} onClick={onDropTile}><Icon n="x" /></button>}</p>}
        {configured
          ? <Composer key={dash} id={`dash-${dash}`} up rows={2} plain keep placeholder={t(ask ? "dc.ph.ask" : live ? "chat.placeholder.steer" : tile ? "dc.ph.tile" : turns.length || tiles.length ? "dc.ph.more" : "dc.ph.first")} tables={turns[turns.length - 1]?.tables ?? []} lockedTables={live?.tables ?? []} running={live?.status === "running"} onSend={(x, _m, tb) => send(x, tb)} onStop={() => void stop()} />
          : <DashModelNeeded />}
        {live?.status === "waiting" && <p className="sm mt"><button className="lnk" onClick={() => void stop()}>{t("composer.stop")}</button></p>}
      </div>
    </>
  );
}

const TRY = ["dc.try.1", "dc.try.2", "dc.try.3"] as const;
/** Пустой дашборд: крупное поле «Опишите, что хотите видеть» и примеры, которые подставляются в поле. */
export function DashStart({ dash, onSent }: { dash: string; onSent: () => void }) {
  const configured = useStore((s) => s.info?.model.configured);
  const [seed, setSeed] = useState({ n: 0, text: "" });
  if (!configured) return <DashModelNeeded />;
  return (
    <div className="dc-start">
      <Composer key={seed.n} id={`dash-${dash}`} rows={3} plain keep focus={seed.n > 0} initial={seed.text} placeholder={t("dc.ph.first")} onSend={async (x, _m, tb) => { const ok = await askDashboard(dash, x, tb); if (ok) onSent(); return ok; }} />
      <div className="well">{TRY.map((k) => <button key={k} onClick={() => setSeed((s) => ({ n: s.n + 1, text: t(k) }))}>{t(k)}</button>)}</div>
    </div>
  );
}

export const boardCount = (turn?: Turn): string => { const b = pendingBoard(turn); return b ? tp("dc.waiting", b.items.length) : ""; };

import { type ReactNode, useEffect, useRef, useState } from "react";
import { call } from "../api/client";
import type { Activity, Edit, PlanItem, TableRef, Turn } from "../api/types";
import { getLang, has, t, tp } from "../i18n";
import { formatMoney, formatSeconds } from "../lib/format";
import { go, handleError, loadAnalysis, putAnalysis, putProject } from "../store/actions";
import { getState, putDashTurn, putTurn, set, useStore } from "../store/store";
import { Icon, RefText } from "../ui/kit";
import { Composer } from "./Composer";
import { hide } from "../lib/panels";
import { ModelNeeded, startQuestion } from "./Home";

const KIND_ICON: Record<Activity["kind"], string> = { query: "code", read: "eye", check: "clean", fix: "stale", write: "edit", wait: "clock", think: "find" };

function updateTurn(analysis: string, turn: Turn) {
  if (turn.dashboard) { putDashTurn(getState().project!.path, turn); return; }
  const a = getState().analyses[analysis];
  if (a) putAnalysis(putTurn(a, turn));
}

function Diff({ edit, analysis, project }: { edit: Edit; analysis: string; project: string }) {
  const decide = async (ok: boolean) => {
    try {
      const a = await call(ok ? "edit.accept" : "edit.reject", { project, analysis, edit: edit.id });
      putAnalysis(a);
      putProject(await call("project.get", { project }));
    } catch (e) { handleError(e); }
  };
  const before = (edit.before.sql ?? edit.before.text ?? "").split("\n");
  const after = (edit.after.sql ?? edit.after.text ?? "").split("\n");
  return (
    <div className="diff" role="group" aria-label={t("edit.title", { title: edit.stepTitle })}>
      <header>{t("edit.title", { title: edit.stepTitle })}</header>
      {edit.reason && <p className="sm mut" style={{ padding: "6px 12px 0" }}>{edit.reason}</p>}
      <p className="lb">{t("edit.was")}</p>
      <pre className="was">{before.map((l, i) => <div key={i} style={{ opacity: after.includes(l) ? 0.6 : 1 }}>{l || " "}</div>)}</pre>
      <p className="lb">{t("edit.now")}</p>
      <pre className="now">{after.map((l, i) => <div key={i} style={{ fontWeight: before.includes(l) ? 400 : 600 }}>{l || " "}</div>)}</pre>
      <footer>
        {edit.status === "proposed" ? (
          <>
            <button className="btn pri" onClick={() => void decide(true)}>{t("edit.accept")}</button>
            <button className="btn" onClick={() => void decide(false)}>{t("edit.reject")}</button>
            <button className="lnk" onClick={() => go({ name: "analysis", id: analysis, step: edit.stepId, tab: "sql" })}>{t("edit.showStep")}</button>
          </>
        ) : <span className="chip not_checked">{edit.status === "accepted" ? t("edit.accepted") : t("edit.rejected")}</span>}
      </footer>
    </div>
  );
}

function PlanView({ turn, analysis, project }: { turn: Turn; analysis: string; project: string }) {
  const [add, setAdd] = useState("");
  const live = turn.status === "running" || turn.status === "waiting";
  const save = async (plan: PlanItem[]) => {
    try { updateTurn(analysis, await call("agent.plan", { project, turn: turn.id, plan })); } catch (e) { handleError(e); }
  };
  return (
    <div className="plan">
      <ul aria-label={t("chat.plan")}>
        {turn.plan.map((p) => (
          <li key={p.id} className={`${p.status === "done" ? "done" : ""} ${p.status === "removed" ? "removed" : ""}`}>
            {p.status === "done" ? <Icon n="clean" cls="clean" /> : p.status === "doing" && live ? <Icon n="run" cls="spin" /> : <Icon n="not_checked" />}
            <span className="tx">{p.text}<span className="sr"> ({t(`plan.${p.status}` as never)})</span></span>
            {live && p.status !== "done" && (
              p.status === "removed"
                ? <button className="ib" aria-label={t("plan.restore")} title={t("plan.restore")} onClick={() => void save(turn.plan.map((x) => (x.id === p.id ? { ...x, status: "todo" } : x)))}><Icon n="undo" /></button>
                : <button className="ib" aria-label={t("plan.remove", { text: p.text })} title={t("plan.remove", { text: p.text })} onClick={() => void save(turn.plan.map((x) => (x.id === p.id ? { ...x, status: "removed" } : x)))}><Icon n="x" /></button>
            )}
          </li>
        ))}
      </ul>
      {live && (
        <form className="row mt" onSubmit={(e) => { e.preventDefault(); if (add.trim()) { void save([...turn.plan, { id: `u${turn.plan.length}`, text: add.trim(), status: "todo" }]); setAdd(""); } }}>
          <input className="inp" style={{ minHeight: 28 }} aria-label={t("plan.add")} placeholder={t("plan.add")} value={add} onChange={(e) => setAdd(e.target.value)} />
        </form>
      )}
    </div>
  );
}

/** Причина остановки словами службы и нужное действие рядом: настройки модели, повтор или изменение предела. */
export function TurnStop({ turn, cont }: { turn: Turn; cont: () => void }) {
  const code = (turn.reasonCode ?? (turn.status === "limit" ? "turn_limit" : "")) as string;
  const toSettings = (pri: boolean) => <button className={`btn ${pri ? "pri" : ""}`} onClick={() => go({ name: "settings" })}>{t("chat.stop.openModel")}</button>;
  const retry = <button className="btn" onClick={cont}>{t("common.retry")}</button>;
  const limit = (cont2: boolean) => <><button className="btn pri" onClick={() => go({ name: "settings" })}>{t("chat.limit.change")}</button>{cont2 && <button className="btn" onClick={cont}>{t("chat.continue")}</button>}</>;
  const title = code && has(`chat.stop.${code}`) ? t(`chat.stop.${code}` as never) : t("chat.error");
  const actions = code === "model_auth" ? toSettings(true)
    : code === "model_connection" || code === "model_protocol" ? <>{retry}{toSettings(false)}</>
    : code === "turn_limit" ? limit(true)
    : code === "month_limit" ? limit(false)
    : turn.status === "limit" ? limit(true) : retry;
  return (
    <div className={turn.status === "limit" ? "note warning" : "err"} role="alert">
      {turn.status === "limit" && <Icon n="warning" />}
      <div className="grow"><p><b>{title}</b></p><p className="sm">{turn.reason}</p><p className="mt row wrap">{actions}</p></div>
    </div>
  );
}

/** boards, foot, onContinue — для разговора на дашборде: список изменений, отмена ответа и продолжение там же. */
export function TurnView({ turn, analysis, project, steers, boards, foot, onContinue }: { turn: Turn; analysis: string; project: string; steers: string[]; boards?: ReactNode; foot?: ReactNode; onContinue?: () => void }) {
  const lang = getLang();
  const draft = useStore((s) => s.drafts[turn.id]);
  const [own, setOwn] = useState("");
  const answerQ = async (option: string, text?: string) => {
    try { updateTurn(analysis, await call("agent.answer", { project, turn: turn.id, option, text })); } catch (e) { handleError(e); }
  };
  const cont = onContinue ?? (() => void startQuestion(`${t("chat.continuePrefix")} ${turn.text}`, turn.mode, analysis));
  const u = turn.usage;
  return (
    <div style={{ marginBottom: 24 }}>
      <p className="me">{turn.text}</p>
      {turn.tables && turn.tables.length > 0 && <p className="mut sm turn-tables" style={{ margin: "-8px 0 10px" }} title={turn.tables.map((x) => x.name).join(", ")}><Icon n="db" />{t("pick.turn", { names: turn.tables.map((x) => x.name).join(", ") })}</p>}
      {steers.map((x, i) => <p key={i} className="me" style={{ marginTop: -8 }}>{t("chat.steered", { text: x })}</p>)}
      {turn.plan.length > 0 && <PlanView turn={turn} analysis={analysis} project={project} />}
      {turn.activity.map((a) => (
        <details key={a.id} className="st">
          <summary>
            {a.status === "running" ? <Icon n="run" cls="spin" /> : a.status === "failed" ? <Icon n="blocked" cls="blocked" /> : <Icon n={KIND_ICON[a.kind]} />}
            <span>{a.title}</span><time>{formatSeconds(a.seconds, lang)}</time>
          </summary>
          <div>{a.detail}{a.stepId && analysis && <> · <button className="lnk" onClick={() => go({ name: "analysis", id: analysis, step: a.stepId })}>{t("chat.toStep")}</button></>}</div>
        </details>
      ))}
      {turn.status === "running" && (
        <p className="row mut" style={{ minHeight: 30 }} aria-live="polite"><Icon n="run" cls="spin" />{draft ?? t("chat.working")}</p>
      )}
      {boards}
      {turn.edits.map((e) => <Diff key={e.id} edit={e} analysis={analysis} project={project} />)}
      {turn.question && (
        <div className="ask" role="group" aria-label={t("chat.question")}>
          <b style={{ fontWeight: 600 }}>{turn.question.text}</b>
          <p className="sm mut">{turn.question.basis}</p>
          {turn.question.options.map((o) => (
            <button key={o.id} className="o" onClick={() => void answerQ(o.id)}>{o.label}{o.note && <small>{o.note}</small>}</button>
          ))}
          <form className="row" onSubmit={(e) => { e.preventDefault(); if (own.trim()) void answerQ("other", own.trim()); }}>
            <input className="inp" aria-label={t("chat.ownAnswer")} placeholder={t("chat.ownAnswer")} value={own} onChange={(e) => setOwn(e.target.value)} />
            <button className="btn" type="submit" disabled={!own.trim()}>{t("chat.send")}</button>
          </form>
        </div>
      )}
      {turn.answer && (
        <div className="ans">
          {turn.answer.catalogOnly && <p className="note not_checked" role="note" style={{ marginTop: 0 }}><Icon n="book" /><span>{t("chat.catalogOnly")}</span></p>}
          <p><RefText text={turn.answer.text} refs={turn.answer.refs} /></p>
          {turn.answer.assumptions.map((a, i) => <p key={i} className="note warning"><Icon n="warning" /><span><b>{t("chat.assumption")}</b> {a}</span></p>)}
          {turn.answer.notDone.length > 0 && turn.status === "answered" && <p className="mut sm"><b>{t("chat.notDone")}</b> {turn.answer.notDone.join(" ")}</p>}
        </div>
      )}
      {foot}
      {turn.status === "declined" && <p className="note blocked"><Icon n="blocked" /><span>{turn.reason}</span></p>}
      {(turn.status === "limit" || turn.status === "error") && <TurnStop turn={turn} cont={cont} />}
      {turn.status === "stopped" && (
        <p className="row wrap mt"><span className="mut">{t("chat.stopped")}</span><button className="btn pri" onClick={cont}>{t("chat.continue")}</button></p>
      )}
      {turn.status !== "running" && u.steps > 0 && (
        <p className="mut sm mt" title={t("chat.usage.title")}>{tp("chat.usage.steps", u.steps)} · {tp("chat.usage.tokens", u.inputTokens + u.outputTokens)} · {formatMoney(u.money, lang)} · {formatSeconds(u.seconds, lang)}</p>
      )}
    </div>
  );
}

export function ChatPanel({ analysisId }: { analysisId: string }) {
  const project = useStore((s) => s.project)!;
  const analysis = useStore((s) => s.analyses[analysisId]);
  const configured = useStore((s) => s.info?.model.configured);
  const attach = useStore((s) => (s.attach?.analysis === analysisId ? s.attach : null));
  const body = useRef<HTMLDivElement>(null);
  const [steers, setSteers] = useState<Record<string, string[]>>({});
  const turns = analysis?.conversation ?? [];
  const live = turns.find((x) => x.status === "running" || x.status === "waiting");
  const sig = JSON.stringify(turns.map((x) => [x.id, x.status, x.activity.length, x.edits.length, !!x.answer, !!x.question]));
  useEffect(() => {
    const el = body.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [sig]);
  useEffect(() => { if (!analysis) void loadAnalysis(analysisId); }, [analysisId]); // eslint-disable-line react-hooks/exhaustive-deps
  // новый ход: всегда показываем его начало
  useEffect(() => { const el = body.current; if (el) el.scrollTop = el.scrollHeight; }, [turns.length]);
  const send = async (text: string, mode: "ask" | "work", tables: TableRef[]) => {
    if (live && live.status === "running") {
      try { updateTurn(analysisId, await call("agent.steer", { project: project.path, turn: live.id, text })); setSteers((s) => ({ ...s, [live.id]: [...(s[live.id] ?? []), text] })); } catch (e) { handleError(e); }
      return;
    }
    const at = getState().attach;
    set({ attach: null });
    await startQuestion(text, mode, analysisId, at?.analysis === analysisId ? at.step : undefined, tables);
  };
  const stop = async () => { if (live) try { updateTurn(analysisId, await call("agent.stop", { project: project.path, turn: live.id })); } catch (e) { handleError(e); } };
  return (
    <>
      <div className="ph"><span className="grow">{t("chat.title")}</span><button className="ib" aria-label={t("chat.hide")} title={`${t("chat.hide")} (Ctrl+Alt+B)`} onClick={() => hide("R")}><Icon n="x" /></button></div>
      <div className="pb" ref={body}>
        {turns.length === 0 && configured && (
          <div className="empty"><b>{t("chat.empty.title")}</b><p className="mut">{configured ? t("chat.empty.text") : t("chat.empty.textNoModel")}</p></div>
        )}
        {turns.map((x) => <TurnView key={x.id} turn={x} analysis={analysisId} project={project.path} steers={steers[x.id] ?? []} />)}
      </div>
      <div className="pf">
        {attach && (
          <p className="row sm" style={{ margin: "0 4px 6px" }}><span className="chip not_checked"><Icon n="code" />{t("chat.attached", { title: attach.title })}</span>
            <button className="ib" style={{ width: 24, height: 24 }} aria-label={t("chat.attach.remove")} onClick={() => set({ attach: null })}><Icon n="x" /></button></p>
        )}
        {configured ? (
          <Composer key={analysisId} id="chat" up rows={2} tables={turns[turns.length - 1]?.tables ?? []} lockedTables={live?.tables ?? []} placeholder={live ? t("chat.placeholder.steer") : t("chat.placeholder")} running={live?.status === "running"} onSend={(x, m, tb) => void send(x, m, tb)} onStop={() => void stop()} />
        ) : <ModelNeeded />}
      </div>
    </>
  );
}

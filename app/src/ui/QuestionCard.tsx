import { useState } from "react";
import { call } from "../api/client";
import type { HumanQuestion } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatDateTime } from "../lib/format";
import { go, handleError, putProject, recalcAffected, toast } from "../store/actions";
import { useDirty } from "../lib/dirty";
import { hasStale } from "../lib/stale";
import { useStore } from "../store/store";
import { JobText } from "./JobText";
import { Icon } from "./kit";

/** Предложение пересчитать затронутые ответом расчёты (шаги и плитки). Сами ничего не запускаем: пересчёт только по кнопке. */
export function RecalcOffer({ affected, onDone }: { affected: number; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const stale = useStore((s) => hasStale(s.project)); // по самому проекту: после перезапуска окна карточка не пропадает
  const project = useStore((s) => s.project);
  if (!stale) return null;
  const run = async () => { setBusy(true); try { if (await recalcAffected()) toast(t("q.recalc.done"), "ok"); onDone(); } catch (e) { handleError(e); } finally { setBusy(false); } };
  return (
    <div className="note warning" role="status">
      <Icon n="warning" />
      <div className="grow">
        <p>{affected > 0 ? t("q.recalc.text", { n: tp("q.recalc.count", affected) }) : t("q.recalc.stale")}</p>
        {(project?.analyses.some((a) => a.stale) || project?.dashboards.some((d) => d.stale)) && (
          <p className="mt row wrap" aria-label={t("q.recalc.go")}>
            {project!.analyses.filter((a) => a.stale).slice(0, 4).map((a) => <button key={a.id} className="lnk" onClick={() => go({ name: "analysis", id: a.id })}>{a.title}</button>)}
            {project!.dashboards.filter((d) => d.stale).slice(0, 3).map((d) => <button key={d.id} className="lnk" onClick={() => go({ name: "dashboard", id: d.id })}>{d.title}</button>)}
          </p>
        )}
        <p className="mt"><button className="btn pri" disabled={busy} onClick={() => void run()}>{busy ? t("common.wait") : affected > 0 ? `${t("q.recalc")} (${affected})` : t("q.recalc")}</button></p>
        {busy && <JobText />}
      </div>
    </div>
  );
}

/** Вопрос к человеку: ответить, изменить, отменить, написать своё. Один вид и на «Знаниях», и в паспорте. */
export function QuestionCard({ q, onChanged }: { q: HumanQuestion; onChanged: (affected: number, q: HumanQuestion) => void }) {
  const project = useStore((s) => s.project)!;
  const [editing, setEditing] = useState(false);
  const [free, setFree] = useState<{ option: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useDirty(`answer:${q.id}`, t("close.dirty.answer"), !!free?.text.trim());
  const tz = project.timezone;
  const ans = q.answer;
  const answered = !!ans && !editing;
  const send = async (option: string, note?: string) => {
    setBusy(true);
    try {
      const { affected, ...p } = await call("knowledge.answer", { project: project.path, question: q.id, option, ...(note ? { note } : {}) });
      putProject(p);
      toast(t("knowledge.saved"), "ok");
      setEditing(false); setFree(null);
      onChanged(affected, q);
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  const undo = async () => {
    setBusy(true);
    try {
      const { affected, ...p } = await call("knowledge.unanswer", { project: project.path, question: q.id });
      putProject(p); toast(t("q.undone"), "ok"); setEditing(false); onChanged(affected, q);
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <div className="ask" style={{ margin: 0, alignContent: "start" }} role="group" aria-label={q.text} id={`q-${q.id}`}>
      <b style={{ fontWeight: 600 }}>{q.text}</b>
      <p className="sm mut">{q.basis}</p>
      {answered ? (
        <>
          <p className="row" style={{ gap: 8, alignItems: "flex-start" }}><Icon n="clean" cls="clean" /><span><b>{t("q.yourAnswer")}</b> {ans!.note ? `«${ans!.note}»` : ans!.label}</span></p>
          <p className="sm mut">{t("q.when", { when: formatDateTime(ans!.at, getLang(), tz) })}</p>
          {ans!.changed.length > 0 && <div className="sm"><b>{t("q.effect")}</b><ul style={{ paddingLeft: 18, listStyle: "disc" }}>{ans!.changed.map((c, i) => <li key={i}>{c}</li>)}</ul></div>}
          <p className="row wrap" style={{ gap: 14 }}>
            <button className="lnk" disabled={busy} onClick={() => setEditing(true)}>{t("q.change")}</button>
            <button className="lnk" disabled={busy} onClick={() => void undo()}>{t("q.undo")}</button>
          </p>
        </>
      ) : (
        <>
          {q.previous && <p className="sm" style={{ color: "var(--warn)" }}>{t("q.previous", { answer: `«${q.previous}»` })}</p>}
          {q.options.map((o) => free?.option === o.id ? (
            <form key={o.id} onSubmit={(e) => { e.preventDefault(); if (free.text.trim()) void send(o.id, free.text.trim()); }} style={{ display: "grid", gap: 6 }}>
              <label className="sm" htmlFor={`other-${q.id}`}>{o.label}</label>
              <textarea id={`other-${q.id}`} className="inp" rows={3} autoFocus style={{ padding: "6px 10px", resize: "vertical" }} value={free.text} onChange={(e) => setFree({ option: o.id, text: e.target.value })} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setFree(null); } }} aria-describedby={`other-note-${q.id}`} />
              <small id={`other-note-${q.id}`} className="mut">{t("q.other.note")}</small>
              <span className="row" style={{ gap: 8 }}>
                <button className="btn pri" type="submit" disabled={busy || !free.text.trim()}>{t("common.save")}</button>
                <button className="btn" type="button" onClick={() => setFree(null)}>{t("common.cancel")}</button>
              </span>
            </form>
          ) : (
            <button key={o.id} className="o" disabled={busy} aria-pressed={ans?.option === o.id} onClick={() => (o.freeText ? setFree({ option: o.id, text: ans?.option === o.id ? ans.note ?? "" : "" }) : void send(o.id))}>
              {o.label}{o.note && <small>{o.note}</small>}
            </button>
          ))}
          {q.affects && <p className="sm mut">{t("q.affects", { text: q.affects })}</p>}
          {editing && <p><button className="lnk" onClick={() => { setEditing(false); setFree(null); }}>{t("q.keep")}</button></p>}
        </>
      )}
    </div>
  );
}

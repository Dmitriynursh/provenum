import { useEffect, useState, useSyncExternalStore } from "react";
import { call } from "../api/client";
import type { AnswerEffect, Finding, HumanQuestion } from "../api/types";
import { t } from "../i18n";
import { handleError, putProject, toast } from "../store/actions";
import { useStore } from "../store/store";
import { Dot } from "./kit";
import { QuestionCard, RecalcOffer } from "./QuestionCard";

/** Идентификатор вопроса ядра, из-за которого у проверки оговорка (question): есть не у всех находок. */
export function findingQuestion(f: Finding): string | null {
  return f.question || null;
}

// Список вопросов проекта читается один раз на проект и на число открытых вопросов; после ответа его сбрасывают.
let list: HumanQuestion[] | null = null;
let listKey = "";
let ver = 0;
const subs = new Set<() => void>();
const bump = () => { ver++; subs.forEach((s) => s()); };
export function invalidateQuestions(): void { listKey = ""; list = null; bump(); }

function useQuestions(): HumanQuestion[] | null {
  const project = useStore((s) => s.project);
  useSyncExternalStore((cb) => { subs.add(cb); return () => { subs.delete(cb); }; }, () => ver);
  const key = project ? `${project.path}:${project.questions}:${project.analyses.map((a) => a.stale).join("")}` : "";
  useEffect(() => {
    if (!project || listKey === key) return;
    listKey = key;
    void call("knowledge.list", { project: project.path }).then((d) => { if (listKey === key) { list = d.questions; bump(); } }).catch(() => {});
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return list;
}

/** Открытый вопрос по его номеру: нет в списке или уже отвечен, значит null. */
export function useOpenQuestion(id: string | null): HumanQuestion | null {
  const qs = useQuestions();
  if (!id || !qs) return null;
  const q = qs.find((x) => x.id === id);
  return q && !q.answer ? q : null;
}

/** «Ответить» рядом с оговоркой: карточка вопроса открывается здесь же; после ответа расчёт помечен устаревшим и предлагается пересчитать. */
export function AnswerHere({ id, onChanged }: { id: string | null; onChanged?: () => void }) {
  const q = useOpenQuestion(id);
  const [open, setOpen] = useState(false);
  const [affected, setAffected] = useState<number | null>(null);
  if (q) {
    return (
      <div style={{ marginTop: 8 }}>
        {!open
          ? <button className="btn" onClick={() => setOpen(true)}>{t("find.answer")}</button>
          : <QuestionCard q={q} onChanged={(n) => { setAffected(n); setOpen(false); invalidateQuestions(); onChanged?.(); }} />}
      </div>
    );
  }
  return affected !== null ? <div style={{ marginTop: 8 }}><RecalcOffer affected={affected} onDone={() => { setAffected(null); onChanged?.(); }} /></div> : null;
}

/** Строка наверху анализа: один и тот же вопрос стоит за оговорками нескольких шагов, отвечать на него один раз. */
export function QuestionLine({ id }: { id: string }) {
  const q = useOpenQuestion(id);
  return (
    <>
      {q && <div className="note warning" role="status"><div className="grow"><p><b>{t("find.waiting", { text: q.text })}</b></p></div></div>}
      <AnswerHere id={id} />
    </>
  );
}

/** Что изменит ответ для одного варианта: итог, как его прислала служба. Нет расчёта — нет и числа. */
export function effectTotal(effect: AnswerEffect | null, option: string): string | null {
  return effect?.options.find((o) => o.id === option)?.total ?? null;
}

/** Одна оговорка один раз: строка с вариантами ответа прямо в ней и, если служба сумела посчитать, с итогом при каждом варианте. */
export function CaveatLine({ text, finding, action, stale }: { text: string; finding: Finding; action?: React.ReactNode; stale?: boolean }) {
  const project = useStore((s) => s.project)!;
  const q = useOpenQuestion(findingQuestion(finding));
  const [effect, setEffect] = useState<AnswerEffect | null>(null);
  const [busy, setBusy] = useState(false);
  const [other, setOther] = useState(false);
  useEffect(() => {
    if (!q) return;
    let dead = false;
    setEffect(null);
    call("knowledge.effect", { project: project.path, question: q.id }).then((r) => { if (!dead) setEffect(r.effect ?? null); }).catch(() => {});
    return () => { dead = true; };
  }, [q?.id, project.path]); // eslint-disable-line react-hooks/exhaustive-deps
  const send = async (option: string) => {
    if (!q) return;
    setBusy(true);
    try {
      const { affected: _a, ...p } = await call("knowledge.answer", { project: project.path, question: q.id, option });
      void _a;
      putProject(p);
      toast(t("knowledge.saved"), "ok");
      invalidateQuestions();
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  if (stale && !q) return null; // после ответа расчёт устарел: прежняя оговорка уже не про него
  return (
    <>
      <div className={`cav col ${finding.result === "blocked" ? "blocked" : ""}`} role="status">
        <span className="cavt"><Dot state={finding.result === "blocked" ? "blocked" : "warning"} /><span>{text}{q && !/\?\s*$/.test(text) ? ` ${t("caveat.how")}` : ""}</span></span>
        <span className="cavb">
        {q && q.options.filter((o) => !o.freeText).map((o) => {
          const tot = effectTotal(effect, o.id);
          return <button key={o.id} className="btn" disabled={busy} title={o.note} onClick={() => void send(o.id)}>{o.label}{tot && <>&ensp;<b className="num">{tot}</b></>}</button>;
        })}
        {q && q.options.some((o) => o.freeText) && <button className="btn quiet" aria-expanded={other} onClick={() => setOther(!other)}>{t("caveat.other")}</button>}
        {action}
        </span>
      </div>
      {q && other && <div style={{ margin: "-14px 0 22px" }}><QuestionCard q={q} onChanged={() => { setOther(false); invalidateQuestions(); }} /></div>}
    </>
  );
}

import { useEffect, useRef, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { Finding, HumanQuestion, Passport, RpcError } from "../api/types";
import { getLang, t } from "../i18n";
import { formatDate } from "../lib/format";
import { endToLast, periodColumn } from "../lib/params";
import { closePassport, toast } from "../store/actions";
import { type PassTarget, useStore } from "../store/store";
import { Dot, ErrorBox, Icon, Skeleton, fmtTime, fmtValue } from "../ui/kit";
import { AnswerHere, findingQuestion } from "../ui/AnswerHere";
import { QuestionCard, RecalcOffer } from "../ui/QuestionCard";
import { AcceptDialog, goToStep } from "./Step";


export function PassportPanel({ target }: { target: PassTarget }) {
  const project = useStore((s) => s.project)!;
  const analyses = useStore((s) => s.analyses);
  const [data, setData] = useState<Passport | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [tick, setTick] = useState(0);
  const [accept, setAccept] = useState<Finding | null>(null);
  const lang = getLang();
  const head = useRef<HTMLHeadingElement>(null);
  const silent = useRef(false);
  const compare = useRef(false);
  const before = useRef<{ display: string; verdict: string } | null>(null);
  const [questions, setQuestions] = useState<HumanQuestion[] | null>(null); // открытые вопросы, показанные прямо в паспорте
  const [changed, setChanged] = useState<string | null>(null);
  const openAsk = async () => { try { setQuestions((await call("knowledge.list", { project: project.path })).questions.filter((q) => !q.answer)); } catch (e) { setErr(toRpcError(e)); } };
  const afterAnswer = async (affected: number, q: HumanQuestion) => {
    if (data && !before.current) before.current = { display: data.display, verdict: data.verdict };
    // сразу показываем, что изменилось в знании; новое число и вывод будут после пересчёта
    const all0 = (await call("knowledge.list", { project: project.path }).catch(() => null))?.questions ?? [];
    const changedNow = all0.find((x) => x.id === q.id)?.answer?.changed ?? [];
    setChanged(changedNow.length ? t("q.passport.knowledge", { what: changedNow.join("; ") }) : null);
    silent.current = true;
    const all = (await call("knowledge.list", { project: project.path }).catch(() => null))?.questions ?? [];
    setQuestions(all.filter((q) => !q.answer));
    setRecalc(affected);
    setTick((x) => x + 1);
  };
  const [recalc, setRecalc] = useState(0);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    opener.current = document.activeElement;
    head.current?.focus({ preventScroll: true });
    return () => { const o = opener.current as HTMLElement | null; if (o && document.contains(o)) o.focus({ preventScroll: true }); };
  }, []);
  useEffect(() => {
    let dead = false;
    // повтор после ответа на вопрос обновляет паспорт на месте, без мигания скелетом
    if (!silent.current) setData(null);
    setErr(null);
    call("result.passport", { project: project.path, ref: target.ref, column: target.column, ...(target.row !== undefined ? { row: target.row } : { key: target.key ?? {} }) })
      .then((p) => {
        if (dead) return;
        silent.current = false;
        // новый вывод сравниваем с прежним только после пересчёта; сразу после ответа он «устарело»
        const b = compare.current ? before.current : null;
        if (b) { before.current = null; compare.current = false; }
        if (b) setChanged(b.display !== p.display ? t("q.passport.changed", { was: b.display, now: p.display }) : b.verdict !== p.verdict ? t("q.passport.same", { now: p.verdict }) : null);
        setData(p);
      })
      .catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [target.ref, target.column, JSON.stringify(target.key), target.row, tick, project.path]);

  const analysisId = data?.stepId ? Object.values(analyses).find((a) => a.steps.some((s) => s.id === data.stepId))?.id : undefined;
  const v = data ? fmtValue(data.value, data.unit, data.display) : null;
  const dateAssumed = !!data?.assumptions.length;
  const [full, setFull] = useState(false);
  const shown = data ? (data.stale && data.state !== "blocked" ? "stale" : data.state) : "not_checked";
  const sqlLines = data?.sql ? data.sql.split("\n") : [];
  const copy = () => { if (v) { void navigator.clipboard?.writeText(v.full); toast(t("common.copied")); } };
  return (
    <>
      <div className="ph"><h2 className="grow" ref={head} tabIndex={-1} style={{ fontSize: "inherit", fontWeight: 600, outline: 0 }}>{t("passport.title")}</h2>
        <button className="ib" aria-label={t("passport.close")} title={`${t("passport.close")} (Esc)`} onClick={closePassport}><Icon n="x" /></button></div>
      <div className="pb">
        {err && <ErrorBox error={err} onRetry={() => setTick((x) => x + 1)} />}
        {!err && !data && <Skeleton lines={5} />}
        {data && v && (
          <ol className="pt">
            <li>
              <i />
              <h3>{data.title}</h3>
              <div className="big num" title={v.full}>{v.short}</div>
              {v.unit && <p className="mut">{v.unit}</p>}
              {v.full !== v.short && <p className="mut sm num">{v.full}</p>}
              {/* пока не пересчитано: вывод «Устарело», «Можно верить» только после пересчёта; запрет остаётся запретом */}
              <div className="verd">
                <Dot state={shown} />
                <span>
                  {data.stale && data.state !== "blocked"
                    ? <><b style={{ fontWeight: 500 }}>{t("state.stale")}</b> <span className="mut">{t(data.staleReason === "knowledge" ? "stale.knowledge" : "stale.changed")}. {t("passport.recalcHint")}</span></>
                    : <b style={{ fontWeight: 500 }}>{data.verdict}</b>}
                  {data.stale && data.state === "blocked" && <span className="mut sm"><br />{t(data.staleReason === "knowledge" ? "stale.knowledge" : "stale.changed")}</span>}
                </span>
              </div>
              {changed && <p className="note clean" role="status"><Icon n="clean" /><span>{changed}</span></p>}
              {(recalc > 0 || before.current !== null) && <RecalcOffer affected={recalc} onDone={() => { setRecalc(0); silent.current = true; compare.current = true; setTick((x) => x + 1); }} />}
              {questions && questions.length > 0 && <div style={{ display: "grid", gap: 10, marginTop: 10 }}>{questions.map((q) => <QuestionCard key={q.id} q={q} onChanged={(n, q) => void afterAnswer(n, q)} />)}</div>}
            </li>
            <li>
              <i />
              <h3>{t("passport.calc")}</h3>
              {data.reading && <p>{data.reading}</p>}
              {data.period && <p className="mut sm">{t("passport.period")}: {t("params.from")} {formatDate(data.period.start, lang)} {t("params.to")} {formatDate(endToLast(data.period.end), lang)}{data.period.column ? `, ${periodColumn(data.period.column)}` : ""}. {t("passport.lastIncluded")}</p>}
              {data.filters.length > 0 && <p className="mut sm">{t("passport.filters")}: {data.filters.join("; ")}</p>}
              {data.sql && <pre className="code" aria-label={t("passport.sql")}>{(full ? sqlLines : sqlLines.slice(0, 5)).join("\n")}</pre>}
              <p className="row wrap" style={{ marginTop: 6 }}>
                {sqlLines.length > 5 && <button className="lnk sm" onClick={() => setFull(!full)}>{full ? t("passport.sql.less") : t("passport.sql.all")}</button>}
              </p>
              {data.truncated && <p className="note warning"><Icon n="warning" /><span>{t("passport.truncated")}</span></p>}
            </li>
            <li>
              <i />
              <h3>{t("checks.title")}</h3>
              {data.findings.length === 0 && data.assumptions.length === 0 ? <p className="mut sm">{t("passport.noChecks")}</p> : (
                <ul>
                  {data.findings.map((f) => {
                    const acc = data.accepted.find((a) => a.check === f.id);
                    const st = acc ? "accepted" : f.result;
                    return (
                      <li key={f.id} className="ck">
                        <Dot state={st} />
                        <span>{f.title}
                          <small>{acc ? t("checks.accepted", { reason: acc.reason }) : f.message}</small>
                          {!acc && f.fix && f.result !== "clean" && <small>{f.fix}</small>}
                          {!acc && f.result !== "clean" && analysisId && f.id !== "Ч-01" && f.id !== "Ч-18" && <button className="lnk sm" onClick={() => setAccept(f)}>{t("checks.accept")}</button>}
                          {!acc && f.result !== "clean" && findingQuestion(f) && <AnswerHere id={findingQuestion(f)} onChanged={() => { silent.current = true; setTick((x) => x + 1); }} />}
                        </span>
                      </li>
                    );
                  })}
                  {data.assumptions.map((a, i) => <li key={`as${i}`} className="ck"><Dot state="warning" label={t("passport.assumptions")} /><span>{a}<small>{t("passport.assumption.note")}</small></span></li>)}
                </ul>
              )}
              {data.knowledge.length > 0 && (
                <>
                  <h4>{t("passport.knowledge")}</h4>
                  <ul>{data.knowledge.map((k) => <li key={k.id} className="ck"><Dot state={k.status === "confirmed" ? "accepted" : k.status === "verified" ? "clean" : k.status === "assumed" ? "warning" : "not_checked"} label={t(`fact.${k.status}` as never)} /><span>{k.text}<small>{t(`fact.${k.status}` as never)}</small></span></li>)}</ul>
                </>
              )}
            </li>
            <li className="src">
              <i />
              <h3>{t("passport.source")}</h3>
              <b style={{ fontWeight: 600 }}>{data.source === "local" ? t("step.source.local") : data.source}</b>
              <div className="mut">
                {data.tables.length > 0 && <div>{data.tables.join(", ")}</div>}
                {data.dataUntil && <div>{t("analysis.dataUntil", { date: formatDate(data.dataUntil, lang) })}</div>}
                <div>{t("passport.executed")}: {fmtTime(data.executedAt)}</div>
              </div>
            </li>
          </ol>
        )}
      </div>
      {data && (
        <div className="pfoot">
          {dateAssumed && (data.state === "warning" || data.state === "not_checked") && questions === null
            ? <button className="btn pri" onClick={() => void openAsk()}>{t("passport.confirm")}</button> : null}
          <button className="btn" onClick={copy}>{t("passport.copy")}</button>
          {data.stepId && analysisId && <button className="btn quiet" onClick={() => goToStep(analysisId, data.stepId!, "sql")}>{t("passport.openStep")}</button>}
        </div>
      )}
      {accept && analysisId && data?.stepId && <AcceptDialog project={project.path} analysis={analysisId} step={data.stepId} finding={accept} onClose={() => { setAccept(null); setTick((x) => x + 1); }} />}
    </>
  );
}

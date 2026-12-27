import { useEffect, useState } from "react";
import { call } from "../api/client";
import { getLang, t, tp } from "../i18n";
import { formatDate } from "../lib/format";
import { drafts, useDraft } from "../lib/draft";
import { useDirty } from "../lib/dirty";
import { editParams, paramsKey, periodProblem } from "../store/edits";
import { SaveBanner } from "../ui/SaveBanner";
import { analysisKey, isBlocking, saves } from "../lib/queue";
import { defaultSource, latestDataUntil, periodBeyondData } from "../lib/params";
import { go, handleError, loadAnalysis, putAnalysis, putProject, redo, toast, undo, waitJob } from "../store/actions";
import { useStore } from "../store/store";
import { Dot, Empty, Icon, MoreMenu, Skeleton, StateChips } from "../ui/kit";
import { CaveatLine } from "../ui/AnswerHere";
import { ChatPanel } from "./Chat";
import { Frame } from "./Frame";
import { ParamMenu } from "../ui/ParamMenu";
import { useItemMenu } from "../ui/Items";
import { DistrustDialog, StepBlock, distrustReason, saveStep } from "./Step";

export function AnalysisScreen({ id, step, tab }: { id: string; step?: string; tab?: "chart" | "table" | "sql" }) {
  const project = useStore((s) => s.project)!;
  const analysis = useStore((s) => s.analyses[id]);
  const configured = useStore((s) => s.info?.model.configured);
  const [running, setRunning] = useState<Record<string, string>>({});
  const [missing, setMissing] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [exportAsk, setExportAsk] = useState(false);
  const menu = useItemMenu();
  useDirty(`analysis-title:${id}`, t("close.dirty.title", { name: analysis?.title ?? "" }), renaming !== null && renaming !== analysis?.title);
  const shownParams = useDraft(paramsKey(project.path, id), analysis?.params ?? []); // последнее введённое, пока оно не сохранено
  // строка «устарело» уходит после пересчёта: место под ней остаётся, иначе «Выполнить» и всё ниже прыгают вверх и повторный щелчок мимо
  const staleNow = analysis?.steps.filter((s0) => s0.stale).length ?? 0;
  const [hadStale, setHadStale] = useState(false);
  useEffect(() => { setHadStale(false); }, [id]);
  useEffect(() => { if (staleNow > 0) setHadStale(true); }, [staleNow]);

  useEffect(() => { if (!analysis) void loadAnalysis(id).then((a) => setMissing(!a)); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (step && analysis) setTimeout(() => document.getElementById(`step-${step}`)?.scrollIntoView({ block: "center" }), 60);
  }, [step, !!analysis]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!analysis) return missing ? (
    <div className="bd rowfull"><Empty title={t("analysis.missing.title")} text={t("analysis.missing.text")}><button className="btn" onClick={() => go({ name: "home" })}>{t("common.toHome")}</button></Empty></div>
  ) : <div className="bd rowfull"><Skeleton lines={5} /></div>;

  const run = async (stepId?: string, selection?: string) => {
    // «Выполнить» ждёт конца очереди сохранений; неудачное сохранение: расчёт не запускаем
    const pp = periodProblem(drafts.get(paramsKey(project.path, id), analysis.params)); // свежий черновик, а не значение при отрисовке
    if (pp) { toast(t(pp.kind === "missing" ? "params.setPeriod" : "params.fixPeriod"), "error"); return; } // конец раньше начала: ждём верного периода
    // ждём очередь; запросы и параметры, которые не сохранились, расчёт блокируют (названия нет); баннер сверху говорит, что именно
    await saves.idle(analysisKey(project.path, id));
    if (saves.failures(analysisKey(project.path, id), isBlocking).length) { toast(t("save.failed"), "error"); return; }
    try {
      const { job } = await call("step.run", { project: project.path, analysis: id, step: stepId, selection });
      const ids = stepId ? [stepId] : analysis.steps.filter((s) => s.stale && s.kind === "sql").map((s) => s.id);
      setRunning((r) => ({ ...r, ...Object.fromEntries(ids.map((i) => [i, job])) }));
      try { await waitJob(job); } catch (e) { if ((e as { rpc?: { code: string } }).rpc?.code === "canceled") toast(t("step.cancelled")); /* остальные ошибки видны на самом шаге */ }
      await loadAnalysis(id);
      putProject(await call("project.get", { project: project.path }));
    } catch (e) { handleError(e); }
    finally { setRunning((r) => { const n = { ...r }; (stepId ? [stepId] : Object.keys(n)).forEach((k) => delete n[k]); return n; }); }
  };
  const stop = (job: string) => void call("job.cancel", { job }).catch(handleError);
  const staleCount = analysis.steps.filter((s) => s.stale).length;
  const src = project.sources.find((s) => s.id === analysis.steps.find((x) => x.source)?.source);
  const until = src?.dataUntil;
  const lang = getLang();
  const addStep = async (kind: "sql" | "text") => {
    // пустой запрос служба сохраняет черновиком: он не пропадает при уходе с экрана
    const a = await saveStep(project.path, id, { kind, title: kind === "sql" ? t("step.new.sql") : t("step.new.text"), after: analysis.steps.at(-1)?.id ?? null, source: defaultSource(project.sources), text: kind === "text" ? t("step.new.textBody") : undefined });
    if (a) {
      const sid = a.steps.at(-1)!.id;
      setTimeout(() => {
        document.getElementById(`step-${sid}`)?.scrollIntoView({ block: "center" });
        (document.querySelector(`#step-${sid} .cm-content`) as HTMLElement | null)?.focus(); // курсор сразу в редакторе
      }, 120);
    }
  };
  // изменения анализа (период, параметры, название) идут в службу по одному; ответ на старое не перетирает новое в окне
  const qkey = analysisKey(project.path, id);
  const saveTitle = (title: string) => saves.run(qkey, "title", async () => {
    const a = await call("analysis.update", { project: project.path, analysis: id, title });
    if (saves.pending(qkey) <= 1) { putAnalysis(a); putProject(await call("project.get", { project: project.path })); }
  }, t("analysis.rename")).catch(handleError);
  const rename = async (name: string) => {
    await saveTitle(name);
    setRenaming(null);
  };
  const pendingEdits = analysis.conversation.flatMap((c) => c.edits).filter((e) => e.status === "proposed").length;
  const turnRunning = analysis.conversation.some((c) => c.status === "running");
  // одна оговорка один раз: первая открытая находка. Шаг, из которого она взята, не повторяет её у себя
  const openCaveat = (() => {
    for (const s0 of analysis.steps) {
      const f = s0.findings.find((x) => (x.result === "warning" || x.result === "blocked") && !s0.accepted.some((a) => a.check === x.id));
      if (f) return { step: s0.id, f };
    }
    return null;
  })();
  const skip = openCaveat ? `${openCaveat.step}:${openCaveat.f.id}` : null;
  const stateNow = analysis.steps.some((s0) => s0.stale) ? "stale" as const : analysis.state;
  const du = latestDataUntil(project.sources);
  const beyondNote = shownParams.some((p) => p.type === "date_range" && periodBeyondData(p.value, du)) ? t("params.dataOnlyUntil", { date: formatDate(du!, lang) }) : null;
  const head = (
    <div className="top">
      {renaming === null ? (
        <h1>{analysis.title}</h1>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); void rename(renaming); }} className="row grow"><input className="inp" autoFocus aria-label={t("analysis.rename")} value={renaming} onChange={(e) => setRenaming(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setRenaming(null); } }} /><button className="btn pri" type="submit">{t("common.save")}</button></form>
      )}
      {turnRunning ? <span className="stat"><Icon n="run" cls="spin" />{t("analysis.agentWorking")}</span> : <StateChips state={analysis.state} stale={staleCount > 0} hasResult={analysis.steps.some((s0) => !!s0.result)} />}
      {src && <span className="mut sm">{src.name}{until ? `, ${t("analysis.dataUntil", { date: formatDate(until, lang) })}` : ""}</span>}
      <span className="grow" />
      {beyondNote && <span className="stat" style={{ color: "var(--warn)" }} role="note"><Dot state="warning" />{beyondNote}</span>}
      <ParamMenu project={project.path} dataUntil={latestDataUntil(project.sources)} params={shownParams} onChange={(fn) => void editParams(project.path, id, analysis.params, fn)} />
      <button className="ib" aria-label={t("common.undo")} title={`${t("common.undo")} (Ctrl+Z)`} disabled={!project.canUndo} onClick={() => void undo()}><Icon n="undo" /></button>
      <button className="ib" aria-label={t("common.redo")} title={`${t("common.redo")} (Ctrl+Shift+Z)`} disabled={!project.canRedo} onClick={() => void redo()}><Icon n="redo" /></button>
      <button className="btn" onClick={() => (analysis.steps.some((s0) => s0.state === "blocked" && s0.result) ? setExportAsk(true) : go({ name: "export", what: { analysis: id } }))}><Icon n="down" />{t("analysis.export")}</button>
      <MoreMenu items={[{ label: t("analysis.rename"), run: () => setRenaming(analysis.title) }, ...menu.items({ kind: "analysis", id, title: analysis.title }).slice(1)]} />
    </div>
  );
  void stateNow;
  const first = analysis.steps[0];
  const leadFirst = first?.kind === "text";
  return (
    <>
    {menu.dialogs}
    <Frame head={head} talk={<ChatPanel analysisId={id} />}>
      <div className="ap">
        {staleCount > 0 ? (
          <div className="cav" role="status"><Dot state="stale" /><span>{tp("analysis.stale", staleCount)}</span><span className="grow" /><button className="btn" onClick={() => void run()} disabled={Object.keys(running).length > 0}>{t("analysis.recalcAll")}</button></div>
        ) : hadStale && (
          <div className="cav" role="status" data-slot="fresh"><Dot state="clean" /><span>{t("analysis.fresh")}</span><span className="grow" /><button className="btn" aria-hidden="true" tabIndex={-1} style={{ visibility: "hidden" }}>{t("analysis.recalcAll")}</button></div>
        )}
        {pendingEdits > 0 && (
          <div className="note not_checked" role="status"><Icon n="edit" /><p className="grow">{tp("analysis.edits", pendingEdits)}</p></div>
        )}
        <SaveBanner saveKey={qkey} />
        {analysis.steps.length === 0 && turnRunning ? (
          <div className="mt2" aria-live="polite"><Skeleton lines={3} /><p className="mut sm">{t("analysis.agentWorking")}…</p></div>
        ) : analysis.steps.length === 0 ? (
          <div className="mt2">
            <Empty title={t("analysis.empty.title")} text={configured ? t("analysis.empty.text") : t("analysis.empty.textNoModel")}>
              <button className="btn pri" onClick={() => void addStep("sql")}>{t("analysis.addSql")}</button>
              <button className="btn" onClick={() => void addStep("text")}>{t("analysis.addText")}</button>
            </Empty>
          </div>
        ) : (
          <>
            {analysis.steps.map((s, i) => (
              <div key={s.id}>
                <StepBlock analysis={analysis} step={s} index={i} running={running[s.id] ?? null} focusTab={step === s.id ? tab : undefined} lead={i === 0 && leadFirst} skip={skip} skipQ={openCaveat?.f.question ?? null}
                  onRun={(sel) => void run(s.id, sel)} onStop={() => stop(running[s.id]!)} />
                {i === 0 && leadFirst && openCaveat && (
                  <CaveatLine stale={staleCount > 0} text={`${openCaveat.f.title}. ${openCaveat.f.message}`} finding={openCaveat.f}
                    action={openCaveat.f.id === "date" && !openCaveat.f.question ? <button className="btn" onClick={() => go({ name: "knowledge" })}>{t("analysis.choose")}</button> : undefined} />
                )}
              </div>
            ))}
            {!leadFirst && openCaveat && (
              <CaveatLine stale={staleCount > 0} text={`${openCaveat.f.title}. ${openCaveat.f.message}`} finding={openCaveat.f}
                action={openCaveat.f.id === "date" && !openCaveat.f.question ? <button className="btn" onClick={() => go({ name: "knowledge" })}>{t("analysis.choose")}</button> : undefined} />
            )}
            <p className="row wrap mt2">
              <button className="btn" onClick={() => void addStep("sql")}><Icon n="plus" />{t("analysis.addSql")}</button>
              <button className="btn" onClick={() => void addStep("text")}><Icon n="plus" />{t("analysis.addText")}</button>
            </p>
          </>
        )}
        {analysis.conversation.at(-1)?.answer?.notDone.length ? (
          <>
            <h2 className="s">{t("analysis.notSay")}</h2>
            {analysis.conversation.at(-1)!.answer!.notDone.map((x, i) => <p key={i}>{x}</p>)}
          </>
        ) : null}
      </div>
    </Frame>
    {exportAsk && <DistrustDialog reason={distrustReason(analysis.steps.filter((x) => x.state === "blocked"))} action={t("distrust.export")} onYes={() => { setExportAsk(false); go({ name: "export", what: { analysis: id } }); }} onClose={() => setExportAsk(false)} />}
    </>
  );
}

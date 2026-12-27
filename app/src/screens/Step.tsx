import { useEffect, useMemo, useRef, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { Analysis, Chart, Finding, ResultInfo, RpcError, Step } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatDuration, isNumericType } from "../lib/format";
import { spanOf } from "../lib/incomplete";
import { formatSql, sqlChanged } from "../lib/sqlFormat";
import { drafts } from "../lib/draft";
import { registerFlush, unregisterFlush, useDirty } from "../lib/dirty";
import { editParams, paramsKey } from "../store/edits";
import { AnswerHere, findingQuestion } from "../ui/AnswerHere";
import { useSaveFailures } from "../ui/SaveBanner";
import { formatDate } from "../lib/format";
import { analysisKey, dashboardKey, saves } from "../lib/queue";
import { invalidParamNames, isRange, latestDataUntil, needsPeriod, paramNames, withMissing } from "../lib/params";
import { mixedUnits } from "../lib/chartOption";
import { resolveColumns } from "../lib/chartOption";
import { calcTile, go, handleError, putAnalysis, putProject, toast, waitJob } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { ChartView, useRows } from "../ui/ChartView";
import { ChartPanel } from "../ui/ChartPanel";
import { firstFree, toSave } from "../lib/tiles";
import { StateChips, StaleNote, Dialog, Dot, ErrorBox, Icon, MoreMenu, Num, RefText, Seg, Skeleton, SlowNote } from "../ui/kit";
import { PinDialog } from "../ui/Items";
import { ResultTable, copyTable } from "../ui/ResultTable";
import { useJobText } from "../ui/JobText";
import { type SchemaTable, SqlEditor } from "../ui/SqlEditor";
import { startQuestion } from "./Home";

type Tab = "chart" | "table" | "sql";
const schemaCache = new Map<string, SchemaTable[]>();

export function useSchema(project: string, analysis: Analysis, upTo: Step): SchemaTable[] {
  const [tables, setTables] = useState<SchemaTable[]>(schemaCache.get(`${project}:${upTo.source}`) ?? []);
  useEffect(() => {
    const k = `${project}:${upTo.source}`;
    if (schemaCache.has(k)) { setTables(schemaCache.get(k)!); return; }
    void call("source.tables", { project, source: upTo.source === "local" ? undefined : upTo.source })
      .then((r) => { const s = r.map((x) => ({ name: x.name, columns: x.columns.filter((c) => !c.hidden).map((c) => c.name) })); schemaCache.set(k, s); setTables(s); })
      .catch(() => {});
  }, [project, upTo.source]);
  return useMemo(() => {
    const steps: SchemaTable[] = [];
    for (const s of analysis.steps) { if (s === upTo) break; if (s.result) steps.push({ name: s.name, columns: s.result.columns.map((c) => c.name) }); }
    return [...tables, ...steps];
  }, [tables, analysis.steps, upTo]);
}

export async function saveStep(project: string, analysis: string, draft: Parameters<typeof call<"step.save">>[1]["step"], name?: string): Promise<Analysis | null> {
  const key = analysisKey(project, analysis);
  try {
    // запрос и источник влияют на число (часть step:<id>), название, график и текст заметки нет (часть meta)
    const part = draft.sql !== undefined || draft.source !== undefined ? `step:${draft.id ?? "new"}` : `meta:${draft.id ?? "new"}`;
    return await saves.run(key, part, async () => {
      const a = await call("step.save", { project, analysis, step: draft });
      if (saves.pending(key) <= 1) { putAnalysis(a); putProject(await call("project.get", { project })); } // за этим сохранением есть новое: старый ответ не показываем
      return a;
    }, t("save.query", { name: name ?? draft.title ?? "" }));
  } catch (e) { handleError(e); return null; }
}

/** Правка текста заметки: пока текст изменён и не сохранён, закрытие программы и уход с экрана спрашивают. */
export function NoteEditor({ step, onSave, onCancel }: { step: Step; onSave: (text: string) => void; onCancel: () => void }) {
  const [draft, setDraft] = useState(step.text ?? "");
  useDirty(`step-text:${step.id}`, t("close.dirty.note", { name: step.title }), draft !== (step.text ?? ""));
  return (
    <>
      <label className="mut sm" htmlFor={`tx-${step.id}`}>{t("step.text.edit")}</label>
      <textarea id={`tx-${step.id}`} className="inp" rows={4} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <p className="row mt"><button className="btn pri" onClick={() => onSave(draft)}>{t("common.save")}</button><button className="btn" onClick={onCancel}>{t("common.cancel")}</button></p>
    </>
  );
}

/** Вопросы, за которыми стоят оговорки нескольких шагов анализа: отвечать на них предлагает строка наверху анализа, а не каждый шаг. */
export function groupedQuestions(a: Analysis): Set<string> {
  const count = new Map<string, number>();
  for (const s of a.steps) for (const q of new Set(s.findings.filter((f) => f.result !== "clean").map(findingQuestion).filter((x): x is string => !!x))) count.set(q, (count.get(q) ?? 0) + 1);
  return new Set([...count].filter(([, n]) => n > 1).map(([q]) => q));
}

const SEV: Record<string, number> = { blocked: 0, warning: 1, not_checked: 2 };

/** Причина предупреждения видна сразу: первая важная находка целиком, остальные раскрываются. */
function FindingsPanel({ step, openTick, onAccept, grouped, skip, skipQ }: { step: Step; openTick: number; onAccept: (f: Finding) => void; grouped: Set<string>; skip?: string | null; skipQ?: string | null }) {
  const [open, setOpen] = useState(false);
  useEffect(() => { if (openTick > 0) setOpen(true); }, [openTick]);
  const pending = step.findings.filter((f) => !step.accepted.some((a) => a.check === f.id) && f.result !== "clean" && `${step.id}:${f.id}` !== skip && !(skipQ && f.question === skipQ)).sort((x, y) => (SEV[x.result] ?? 9) - (SEV[y.result] ?? 9));
  // в анализе с общей оговоркой отдельных жёлтых полос у шагов нет: остальные проверки лежат в списке «Проверки»
  const top = skip ? undefined : pending[0];
  const rest = step.findings.filter((f) => f !== top && `${step.id}:${f.id}` !== skip && !(skipQ && f.question === skipQ));
  if (!top && step.findings.length === 0 && step.accepted.length === 0) return null;
  const canAccept = (f: Finding) => (f.result === "warning" || f.result === "not_checked") && f.id !== "Ч-01" && f.id !== "Ч-18";
  return (
    <div id={`findings-${step.id}`} style={{ marginTop: 10 }}>
      {top && (
        <div className={`note ${top.result}`} role={top.result === "blocked" ? "alert" : "status"} style={{ marginTop: 0 }}>
          <Dot state={top.result} />
          <div className="grow">
            <p><b>{top.title}</b></p>
            {top.message && <p>{top.message}</p>}
            {top.fix && <p className="sm mut">{top.fix}</p>}
            {findingQuestion(top) && !grouped.has(findingQuestion(top)!) && <AnswerHere id={findingQuestion(top)} />}
            {canAccept(top) && <p className="mt"><button className="lnk" onClick={() => onAccept(top)}>{t("checks.accept")}</button></p>}
          </div>
        </div>
      )}
      {rest.length > 0 && (
        <details className="st" style={{ marginTop: 6 }} open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
          <summary><Icon n="chev" /><span>{top ? t("checks.others", { n: rest.length }) : `${t("checks.title")} · ${tp("checks.count", rest.length)}`}</span></summary>
          <div style={{ margin: "2px 0 8px 8px", paddingLeft: 10 }}>
            <ul className="chk">
              {rest.map((f) => {
                const acc = step.accepted.find((x) => x.check === f.id);
                const st = acc ? "accepted" : f.result;
                return (
                  <li key={f.id}>
                    <Dot state={st} />
                    <span>{f.title}<small>{acc ? t("checks.accepted", { reason: acc.reason }) : f.message}</small>
                      {!acc && f.fix && f.result !== "clean" && <small>{f.fix}</small>}
                      {!acc && canAccept(f) && f.result !== "clean" && <button className="lnk" onClick={() => onAccept(f)}>{t("checks.accept")}</button>}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        </details>
      )}
    </div>
  );
}

/** Предупреждение перед тем, как делать плитку или выгрузку из результата, которому верить нельзя. */
export function DistrustDialog({ reason, action, onYes, onClose }: { reason: string; action: string; onYes: () => void; onClose: () => void }) {
  return (
    <Dialog title={t("distrust.title")} onClose={onClose} footer={<><button className="btn pri" onClick={onClose}>{t("common.cancel")}</button><button className="btn" onClick={onYes}>{action}</button></>}>
      <p>{t("distrust.text")}</p>
      {reason && <p className="note blocked"><Icon n="blocked" /><span>{reason}</span></p>}
    </Dialog>
  );
}

/** Главная причина запрета в шаге: текст первой важной находки. */
export function distrustReason(steps: Step[]): string {
  for (const s of steps) {
    const f = s.findings.filter((x) => x.result === "blocked" && !s.accepted.some((a) => a.check === x.id))[0] ?? s.findings.find((x) => x.result === "blocked");
    if (f) return `${f.title}. ${f.message} ${f.fix}`.trim();
    if (s.error) return s.error.message;
  }
  return "";
}

export function AcceptDialog({ project, analysis, step, finding, onClose }: { project: string; analysis: string; step: string; finding: Finding; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    try {
      const s = await call("check.accept", { project, analysis, step, check: finding.id, reason: reason.trim() });
      const a = getState().analyses[analysis];
      if (a) putAnalysis({ ...a, steps: a.steps.map((x) => (x.id === s.id ? s : x)) });
      putProject(await call("project.get", { project }));
      toast(t("checks.accepted.toast"), "ok");
      onClose();
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <Dialog title={t("checks.accept.title")} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{t("common.cancel")}</button><button className="btn pri" disabled={!reason.trim() || busy} onClick={() => void submit()}>{t("checks.accept.do")}</button></>}>
      <p><b>{finding.title}</b></p>
      <p className="mut sm">{finding.message}</p>
      <div className="fld mt"><label htmlFor="acc-r">{t("checks.accept.reason")}</label><textarea id="acc-r" className="inp" value={reason} onChange={(e) => setReason(e.target.value)} placeholder={t("checks.accept.placeholder")} /></div>
      <p className="mut sm">{t("checks.accept.note")}</p>
    </Dialog>
  );
}

/** Настройка вида графика шага: та же панель, что у плитки дашборда. Правка видна сразу и сохраняется сама (с короткой задержкой, чтобы не писать каждую букву). */
export function StepChartPanel({ step, result, analysis, project, onClose }: { step: Step; result: ResultInfo; analysis: string; project: string; onClose: () => void }) {
  const chart: Chart = step.chart ?? { type: "table", y: [] };
  const r = resolveColumns(chart, result.columns);
  const [c, setC] = useState<Chart>({ ...chart, x: chart.x ?? result.columns[r.x]?.name, y: chart.y.length ? chart.y : r.y.map((i) => result.columns[i]!.name) });
  const rows = useRows(project, result, 200);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<Chart | null>(null);
  const fid = `chart:${step.id}`;
  const flush = () => { if (timer.current) clearTimeout(timer.current); timer.current = null; unregisterFlush(fid); const p = pending.current; pending.current = null; if (p) void saveStep(project, analysis, { id: step.id, kind: "sql", chart: p }); };
  useEffect(() => flush, []); // eslint-disable-line react-hooks/exhaustive-deps
  const send = (next: Chart) => { setC(next); pending.current = next; registerFlush(fid, flush); if (timer.current) clearTimeout(timer.current); timer.current = setTimeout(flush, 300); };
  const ci = result.columns.findIndex((x) => x.name === (c.series ?? c.x));
  const values = rows.rows && ci >= 0 ? [...new Set(rows.rows.map((row) => String(row[ci] ?? "")))] : [];
  return <ChartPanel scope="step" heading={step.title} chart={c} columns={result.columns} seriesValues={values} onChange={send} onClose={() => { flush(); onClose(); }} />;
}

export function StepBlock({ analysis, step, index, running: runJob, onRun, onStop: stopRun, focusTab, lead, skip, skipQ }: {
  analysis: Analysis; step: Step; index: number; running: string | null; onRun: (selection?: string) => void; onStop: () => void; focusTab?: Tab; lead?: boolean; skip?: string | null; skipQ?: string | null;
}) {
  const project = useStore((s) => s.project)!;
  const sources = project.sources;
  const configured = useStore((s) => s.info?.model.configured);
  const lang = getLang();
  const isSql = step.kind === "sql";
  // график по колонке валюты или единицы по умолчанию не показываем: длина столбцов в разных единицах ничего не значит
  const risky = !!step.chart && !!step.result && mixedUnits(step.chart, step.result.columns);
  const [tab, setTab] = useState<Tab>(focusTab ?? (!step.result || step.error ? "sql" : step.chart?.type === "table" || !step.chart || risky ? "table" : "chart"));
  const own0 = step.author === "user" && step.kind === "sql";
  const [editing, setEditing] = useState(false);
  const [findTick, setFindTick] = useState(0);
  const [pinAsk, setPinAsk] = useState(false);
  const [pin, setPin] = useState(false);
  const [draft, setDraft] = useState(step.sql ?? "");
  // «Файлы на этом компьютере»: только если в проекте есть файлы или шаг читает другие шаги
  const localOk = sources.some((x) => x.kind === "file") || step.source === "local" || analysis.steps.some((o) => o.id !== step.id && o.kind === "sql" && !!o.name && new RegExp(`\\b${o.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`).test(draft));
  const [editText, setEditText] = useState(false);
  const [checkRes, setCheckRes] = useState<{ findings: Finding[]; error?: RpcError } | null>(null);
  const [showChart, setShowChart] = useState(false);
  const [accept, setAccept] = useState<Finding | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  useDirty(`step-title:${step.id}`, t("close.dirty.title", { name: step.title }), title !== null && title !== step.title);
  const schema = useSchema(project.path, analysis, step);
  const [prep, setPrep] = useState<string | null>(null); // изучение таблиц запроса перед первым запуском: видно и останавливается так же, как расчёт
  const running = runJob ?? prep;
  const onStop = () => { if (prep) void call("job.cancel", { job: prep }).catch(handleError); else stopRun(); };
  const jobText = useJobText(running); // «Первый раз читаю таблицу …» и другие этапы хода
  useEffect(() => { if (focusTab) setTab(focusTab); }, [focusTab]);
  const prevSql = useRef(step.sql ?? "");
  useEffect(() => {
    // своё: не затираем несохранённый набор, только если шаг изменили снаружи
    if (own0 ? draft === prevSql.current : !editing) setDraft(step.sql ?? "");
    prevSql.current = step.sql ?? "";
  }, [step.sql, editing]); // eslint-disable-line react-hooks/exhaustive-deps
  const pa = analysis.id;
  const last = analysis.steps.length - 1;

  const move = async (dir: -1 | 1) => {
    const to = index + dir;
    if (to < 0 || to > last) return;
    const after = dir === -1 ? (to === 0 ? null : analysis.steps[to - 1]!.id) : analysis.steps[to]!.id;
    try { putAnalysis(await call("step.move", { project: project.path, analysis: pa, step: step.id, after })); } catch (e) { handleError(e); }
  };
  const remove = async () => {
    try { putAnalysis(await call("step.delete", { project: project.path, analysis: pa, step: step.id })); putProject(await call("project.get", { project: project.path })); toast(t("step.deleted")); } catch (e) { handleError(e); }
  };
  const saveRun = async (sel?: string) => {
    const bad = invalidParamNames(draft);
    if (bad.length) { toast(t("param.badName", { name: bad[0]! }), "error"); return; }
    // параметры, упомянутые в запросе как {{имя}}, но ещё не описанные, добавляем в анализ с обычными значениями
    const cur = drafts.get(paramsKey(project.path, pa), analysis.params);
    let sources = project.sources;
    if (needsPeriod(draft, cur) && step.source) {
      // период по умолчанию — последний полный месяц данных, а дату данных знает только изученная таблица
      try {
        const { job } = await call("knowledge.prepare", { project: project.path, source: step.source, sql: draft });
        setPrep(job);
        await waitJob(job);
        const fresh = await call("project.get", { project: project.path });
        putProject(fresh);
        sources = fresh.sources;
      } catch (e) {
        if ((e as { rpc?: { code: string } }).rpc?.code === "canceled") { toast(t("step.cancelled")); return; }
        // не вышло: период останется пустым, человек укажет его сам
      } finally { setPrep(null); }
    }
    const withParams = withMissing(draft, cur, latestDataUntil(sources));
    if (withParams.length !== cur.length) {
      const { done } = editParams(project.path, pa, analysis.params, (c) => withMissing(draft, c, latestDataUntil(sources)));
      if (!(await done)) return;
    }
    if (sqlChanged(draft, step.sql)) { const a = await saveStep(project.path, pa, { id: step.id, kind: "sql", sql: draft.trim() }, step.title); if (!a) return; }
    setEditing(false);
    setCheckRes(null);
    setTab(step.chart && step.chart.type !== "table" && !risky ? "chart" : "table"); // после «Выполнить» человек смотрит результат
    onRun(sel);
  };
  const check = async () => {
    const bad = invalidParamNames(draft);
    if (bad.length) { setCheckRes({ findings: [{ id: "param-name", result: "blocked", title: t("param.badName", { name: bad[0]! }), message: "", fix: "" }] }); return; }
    try { setCheckRes(await call("query.check", { project: project.path, source: step.source ?? "", sql: draft, params: analysis.params })); } catch (e) { setCheckRes({ findings: [], error: toRpcError(e) }); }
  };
  const addToDashboard = async (target: string): Promise<boolean> => {
    try {
      const dk = dashboardKey(project.path, target);
      await saves.idle(dk); // правки этого дашборда, которые ещё сохраняются, не затираем
      let dash = await call("dashboard.get", { project: project.path, dashboard: target });
      const spot = firstFree(dash.tiles.map((x) => x.at), 6, 3); // первое свободное место, куда плитка помещается
      const tid = `t${Date.now()}`;
      const tiles = [...dash.tiles, { id: tid, stepId: step.id, analysisId: pa, title: step.title, at: { ...spot, w: 6, h: 3 }, params: {}, ignores: [] } as unknown as import("../api/types").Tile].map(toSave);
      dash = await saves.run(dk, "dash", () => call("dashboard.save", { project: project.path, dashboard: dash.id, tiles }));
      void calcTile(project.path, dash.id, tid); // график виден на дашборде сразу, без «Обновить»
      putProject(await call("project.get", { project: project.path }));
      toast(t("dash.added", { name: dash.title }), "ok", { label: t("common.open"), run: () => go({ name: "dashboard", id: dash.id }) });
      return true;
    } catch (e) { handleError(e); return false; }
  };
  const fixWithAi = () => void startQuestion(t("step.fixPrompt", { title: step.title, error: step.error?.message ?? "" }), "work", pa);

  // ---------- текстовый шаг
  const menuText = [
    { label: t("step.text.editBtn"), run: () => setEditText(true) },
    { label: t("step.up"), run: () => void move(-1), disabled: index === 0, sep: true },
    { label: t("step.down"), run: () => void move(1), disabled: index === last },
    { label: t("common.delete"), run: () => void remove(), danger: true, sep: true },
  ];
  if (!isSql) {
    return (
      <section className={`blk text ${step.stale ? "old" : ""}`} aria-label={step.title} id={`step-${step.id}`} style={lead ? { marginTop: 0 } : undefined}>
        {editText ? (
          <NoteEditor step={step} onSave={(text) => void saveStep(project.path, pa, { id: step.id, kind: "text", text }).then(() => setEditText(false))} onCancel={() => setEditText(false)} />
        ) : (
          <div className="row" style={{ alignItems: "flex-start" }}>
            <p className={lead ? "lead grow" : "lead sm2 grow"}>{step.text ? <RefText text={step.text} refs={step.refs} /> : <span className="mut">{t("step.text.empty")}</span>}</p>
            <MoreMenu items={menuText} />
          </div>
        )}
        {(step.stale || step.author !== "user") && !editText && (
          <p className="mut sm" style={{ marginTop: 4 }}>{step.stale ? <StaleNote stale reason={step.staleReason} /> : null}{step.stale && step.author !== "user" ? " · " : ""}{step.author !== "user" ? t(`author.${step.author}` as never) : ""}</p>
        )}
      </section>
    );
  }

  const result = step.result;
  const busy = !!running;
  const own = step.author === "user"; // шаг пишет человек: редактор открыт всегда
  const distrust = !!result && step.state === "blocked";
  // один столбец и одна строка: это число, а не таблица
  const singleNumber = !!result && result.rows === 1 && result.columns.length === 1 && isNumericType(result.columns[0]!.type);
  const numState = step.stale && step.state !== "blocked" ? ("stale" as const) : step.state;
  const openFindings = step.findings.filter((f) => !step.accepted.some((a) => a.check === f.id) && f.result !== "clean");
  const editorOpen = own || editing;
  const sqlTab = tab === "sql";
  const showTab: Tab = tab;
  const editor = (
    <>
      <SqlEditor minRows={3} value={editorOpen ? draft : step.sql ?? ""} readOnly={!editorOpen} onChange={setDraft} schema={schema} errorPos={step.error?.position ?? checkRes?.error?.position}
        placeholder={t("editor.placeholder")} onBlur={(next) => { if (next && document.getElementById(`step-${step.id}`)?.contains(next)) return; /* фокус ушёл на кнопку этого же шага: «Выполнить» сохранит сама, перерисовка съела бы щелчок */ if (own && sqlChanged(draft, step.sql)) void saveStep(project.path, pa, { id: step.id, kind: "sql", sql: draft }); }}
        onRun={(sel) => { if (editorOpen) void saveRun(sel ?? undefined); }} />
      {editorOpen ? (
        <>
          <div className="fgrid mt">
            <div className="fld"><label htmlFor={`src-${step.id}`}>{t("step.source")}</label>
              <select id={`src-${step.id}`} className="inp" value={step.source ?? ""} onChange={(e) => void saveStep(project.path, pa, { id: step.id, kind: "sql", source: e.target.value })}>
                {sources.filter((s) => s.kind !== "file").map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}{localOk && <option value="local">{t("step.source.local")}</option>}</select></div>
          </div>
          <p className="row wrap">
            <button className="btn pri" disabled={busy || !draft.trim()} onClick={() => void saveRun()}>{t("step.exec")}</button>
            <button className="btn" onClick={() => setDraft(formatSql(draft))}>{t("step.format")}</button>
            <button className="btn" disabled={!draft.trim()} onClick={() => void check()}>{t("step.check")}</button>
            {!own && <button className="btn" onClick={() => { setEditing(false); setDraft(step.sql ?? ""); setCheckRes(null); }}>{t("common.cancel")}</button>}
            <span className="mut sm">{t("step.exec.hint")}</span>
          </p>
          {/* пояснение к {{период.end}} стоит под кнопками: исчезая, оно не сдвигает «Выполнить» */}
          {draft && drafts.get(paramsKey(project.path, pa), analysis.params).filter((p) => p.type === "date_range" && isRange(p.value) && p.value.end && draft.includes(`{{${p.name}.end}}`)).map((p) => (
            <p key={p.name} className="mut sm" style={{ marginTop: 6 }}>{t("params.queryEnd", { token: `{{${p.name}.end}}`, date: formatDate((p.value as { end: string }).end, getLang()) })}</p>
          ))}
          {checkRes?.error && <ErrorBox error={checkRes.error} />}
          {checkRes && !checkRes.error && (checkRes.findings.length === 0 ? <p className="note clean"><Icon n="clean" cls="clean" /><span>{t("step.check.ok")}</span></p> : checkRes.findings.map((f) => <p key={f.id} className="note warning"><Icon n="warning" /><span><b>{f.title}</b>. {f.message} {f.fix}</span></p>))}
        </>
      ) : <p className="mt"><button className="btn" onClick={() => { setEditing(true); setDraft(step.sql ?? ""); }}><Icon n="edit" />{t("step.edit")}</button></p>}
    </>
  );
  // пустой результат при заданном периоде: подсказываем, что за этот период данных нет, и по какую дату они есть
  const usedParams = paramNames(step.sql ?? "");
  const noDataForPeriod = !!result && result.rows === 0 && analysis.params.some((p) => p.type === "date_range" && usedParams.includes(p.name));
  const until = latestDataUntil(project.sources);
  const unsaved = useSaveFailures(analysisKey(project.path, pa)).some((f) => f.part === `step:${step.id}`);
  const resultView = busy ? (
    <div aria-live="polite">
      <Skeleton lines={3} />
      <p className="row"><Icon n="run" cls="spin" /><span className="mut sm" data-job-text>{jobText ?? t("step.running")}</span><button className="btn" onClick={onStop}><Icon n="stop" />{t("step.stop")}</button></p>
      {running && <SlowNote />}
    </div>
  ) : step.error ? (
    <ErrorBox error={step.error} onRetry={() => onRun()} retryLabel={t("step.retry")}>
      <button className="btn" onClick={() => { setTab("sql"); setEditing(true); }}>{t("step.edit")}</button>
      {configured && <button className="btn" onClick={fixWithAi}>{t("step.fixAi")}</button>}
    </ErrorBox>
  ) : !result ? (
    <div className="empty"><b>{t("step.notRun.title")}</b><p className="mut">{t("step.notRun.text")}</p><button className="btn pri" onClick={() => onRun()}>{t("step.run")}</button></div>
  ) : (
    <div className={distrust ? "distrust" : ""}>
      {distrust && <p className="note blocked" role="alert" style={{ marginTop: 0 }}><Icon n="blocked" /><span><b>{t("state.distrust")}</b>. {t("distrust.short")}</span></p>}
      {unsaved && <p className="note warning" role="status"><Icon n="warning" /><span>{t("save.oldNumber")}</span></p>}
      {noDataForPeriod && <p className="note warning" role="status"><Icon n="warning" /><span>{t("step.noPeriodData")}{until ? ` ${t("step.dataUntil", { date: formatDate(until, getLang()) })}` : ""}</span></p>}
      <div className={showChart && showTab === "chart" ? "cfg-split" : ""}>
        <div className="cfg-main">
          {singleNumber ? <ChartView chart={{ type: "number", y: [result.columns[0]!.name] }} result={result} project={project.path} state={numState} />
            : showTab === "table" ? <ResultTable result={result} project={project.path} onRerun={() => onRun()} state={numState} />
            : <ChartView chart={step.chart} result={result} project={project.path} state={numState} onRerun={() => onRun()} span={spanOf(drafts.get(paramsKey(project.path, pa), analysis.params), sources.find((x) => x.id === step.source)?.dataUntil ?? latestDataUntil(project.sources))} />}
        </div>
        {showChart && showTab === "chart" && <aside className="cfg-side" aria-label={t("chart.settings")}><StepChartPanel key={step.id} step={step} result={result} analysis={pa} project={project.path} onClose={() => setShowChart(false)} /></aside>}
      </div>
    </div>
  );
  const menuSql = [
    { label: t("step.rename"), run: () => setTitle(step.title) },
    ...(result && showTab === "chart" && !sqlTab ? [{ label: t("chart.settings"), run: () => setShowChart(!showChart) }] : []),
    ...(result && showTab === "table" ? [{ label: t("table.copy"), run: () => copyTable.get(result.ref)?.() }] : []),
    { label: t("step.up"), run: () => void move(-1), disabled: index === 0, sep: true },
    { label: t("step.down"), run: () => void move(1), disabled: index === last },
    { label: t("common.delete"), run: () => void remove(), danger: true, sep: true },
  ];
  return (
    <section className={`blk ${step.stale ? "old" : ""}`} id={`step-${step.id}`} aria-label={step.title}>
      <header>
        {title === null ? (
          <h2>{step.title} {unsaved && <span className="chip warning"><Dot state="warning" />{t("save.markUnsaved")}</span>} <span className="mut sm" style={{ fontWeight: 400 }}>{step.author !== "user" ? t(`author.${step.author}` as never) : ""}</span></h2>
        ) : (
          <form className="row grow" onSubmit={(e) => { e.preventDefault(); void saveStep(project.path, pa, { id: step.id, kind: "sql", title }).then(() => setTitle(null)); }}>
            <input className="inp" autoFocus aria-label={t("step.rename")} value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setTitle(null); } }} />
            <button className="btn pri" type="submit">{t("common.save")}</button>
          </form>
        )}
        <Seg<Tab> label={t("step.view")} value={tab} onChange={(v) => { setTab(v); }} options={[{ id: "chart", label: t("step.tab.chart") }, { id: "table", label: t("step.tab.table") }, { id: "sql", label: t("step.tab.sql") }]} />
        <MoreMenu items={menuSql} />
      </header>
      <div className="bd2">
        {sqlTab ? (
          <>
            {editor}
            {step.error && !editing && <div className="mt"><ErrorBox error={step.error} /></div>}
          </>
        ) : (
          <>
            {resultView}
            {!busy && !step.error && result && <FindingsPanel step={step} openTick={findTick} onAccept={setAccept} grouped={groupedQuestions(analysis)} skip={skip} skipQ={skipQ} />}
          </>
        )}
      </div>
      <footer>
        <StateChips state={step.state} stale={step.stale} hasResult={!!result} /><StaleNote stale={step.stale && !!result} reason={step.staleReason} />
        {result && <span>{tp("common.rows", result.rows)} · {formatDuration(result.durationMs, lang)}{result.truncated ? ` · ${t("table.truncated")}` : ""}</span>}
        {step.author === "agent_edited_by_user" && <span>{t("step.editedByYou")}</span>}
        {openFindings.length > 0 && !busy && <button className="lnk sm" onClick={() => { setFindTick((n) => n + 1); document.getElementById(`findings-${step.id}`)?.scrollIntoView({ block: "nearest" }); }}>{tp("checks.open", openFindings.length)}</button>}
        <span className="grow" />
        {step.stale && !busy && <button className="lnk sm" onClick={() => onRun()}>{t("step.recalc")}</button>}
        {result && <button className="lnk sm" onClick={() => (distrust ? setPinAsk(true) : setPin(true))}>{t("step.pin")}</button>}
      </footer>
      {accept && <AcceptDialog project={project.path} analysis={pa} step={step.id} finding={accept} onClose={() => setAccept(null)} />}
      {pinAsk && <DistrustDialog reason={distrustReason([step])} action={t("distrust.pin")} onYes={() => { setPinAsk(false); setPin(true); }} onClose={() => setPinAsk(false)} />}
      {pin && <PinDialog title={step.title} onPick={addToDashboard} onClose={() => setPin(false)} />}
    </section>
  );
}

export function goToStep(analysis: string, step: string, tab: Tab): void {
  go({ name: "analysis", id: analysis, step, tab });
  set({ passport: null });
}
void Num;

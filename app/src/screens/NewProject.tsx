import { useEffect, useRef, useState } from "react";
import { call, onFileDrop, pickFiles, toRpcError } from "../api/client";
import type { ColumnType, FileInspect, PgConfig, RpcError, Source, TestReport } from "../api/types";
import { errorText, t, tp } from "../i18n";
import { forceGo, go, handleError, putProject, toast } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { Dialog, Dot, Empty, ErrorBox, Icon, Skeleton, SlowNote, radioKeys } from "./../ui/kit";
import { parsePgUrl } from "../lib/pgurl";
import { TimeZoneSelect, systemZone } from "../ui/TimeZoneSelect";
import { latestOnly, once } from "../lib/lazy";
import { FilePreview } from "../ui/FilePreview";

/** Заголовок экрана и прокручиваемая область со страницей внутри. */
function Shell({ title, sub, children, actions }: { title: string; sub?: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <>
      <div className="top"><h1>{title}</h1>{sub && <span className="mut">{sub}</span>}<span className="grow" />{actions}</div>
      <div className="bd"><div className="page" style={{ margin: "0 auto", padding: "4px 0 40px" }}>{children}</div></div>
    </>
  );
}

type Stage = "choose" | "files" | "db";
const TYPES: ColumnType[] = ["text", "integer", "decimal", "float", "date", "datetime", "boolean", "other"];

export function NewProject({ into, startStage }: { into?: string; startStage?: "db" }) {
  const [stage, setStage] = useState<Stage>(startStage ?? "choose");
  const [name, setName] = useState("");
  const [tz, setTz] = useState(systemZone());
  const [path, setPath] = useState(into ?? "");
  const [queue, setQueue] = useState<string[]>([]);
  const busy = false;
  const [over, setOver] = useState(false);
  const [sources, setSources] = useState<Source[]>([]);
  const nameRef = useRef<HTMLInputElement>(null);
  const existing = useStore((s) => s.project);
  const projectPath = path || into || "";
  useEffect(() => { if (stage === "choose") set({ wizardDirty: name.trim() !== "" }); }, [name, stage]);
  useEffect(() => () => set({ wizardDirty: false }), []);
  const created = useRef<string | null>(null); // проект, созданный этим экраном
  const kept = useRef(false); // в проекте уже есть источник или человека ведут на экран источников
  useEffect(() => () => {
    // ушли с экрана, не добавив данных: пустой «Новый проект» не оставляем в списке
    const p = created.current;
    if (p && !kept.current) {
      // сначала убираем проект из окна: иначе обновление по событию службы обратится к уже забытой папке и покажет ошибку
      if (getState().project?.path === p) set({ project: null });
      void call("project.forget", { path: p }).then((info) => { set({ info }); if (getState().project?.path === p) set({ project: null }); }).catch(() => {});
    }
  }, []);

  // создаётся не больше одного проекта на экран: повторный щелчок и повтор после отказа службы берут тот же
  const latest = useRef({ name, tz });
  latest.current = { name, tz };
  const maker = useRef(once<string>(async () => {
    try {
      const p = await call("project.create", { name: latest.current.name.trim() || t("new.defaultName"), timezone: latest.current.tz });
      putProject(p);
      setPath(p.path);
      created.current = p.path;
      return p.path;
    } catch (e) {
      handleError(e);
      return null;
    }
  }));
  const ensureProject = async (): Promise<string | null> => (projectPath ? projectPath : maker.current.get());

  const startFiles = async (paths: string[]) => {
    if (paths.length === 0) return;
    // проект создаём позже, при первом «Добавить файл»: пока человек отвечает на вопросы, пустого проекта нет
    setQueue(paths);
    setStage("files");
  };

  useEffect(() => onFileDrop((paths) => void startFiles(paths)), [name, path]); // eslint-disable-line react-hooks/exhaustive-deps

  const choose = async () => {
    try {
      const paths = await pickFiles("data", true);
      await startFiles(paths);
    } catch (e) { handleError(e); }
  };

  /** Источник подключён: проект сразу открывается. Таблицы не изучаются заранее, изучатся при первом использовании. */
  const openProject = async (list: Source[]) => {
    set({ wizardDirty: false }); // мастер закончен: уход с экрана вопроса не вызывает
    setSources(list);
    try {
      putProject(await call("project.get", { project: projectPath || created.current || "" }));
      set({ analyses: {}, dashboards: {} });
      forceGo({ name: "home" });
      toast(connectedText(list), "ok");
    } catch (e) { handleError(e); }
  };

  if (stage === "files" && queue.length > 0) {
    return (
      <FileWizard
        key={queue[0]}
        project={projectPath}
        ensure={ensureProject}
        path={queue[0]!}
        left={queue.length - 1}
        onOther={(p) => setQueue([p, ...queue.slice(1)])}
        onSkip={() => { const rest = queue.slice(1); if (rest.length) setQueue(rest); else if (sources.length) void openProject(sources); else setStage("choose"); }}
        onDone={(s) => {
          kept.current = true;
          const all = [...sources, s];
          setSources(all);
          const rest = queue.slice(1);
          if (rest.length) setQueue(rest); else void openProject(all);
        }}
      />
    );
  }
  if (stage === "db") {
    return <DbForm project={projectPath} onBack={() => setStage("choose")} onConnected={(s) => { kept.current = true; void openProject([s]); }} onKeep={() => { kept.current = true; }} ensure={ensureProject} />;
  }

  const cancel = () => go(into ? { name: "sources" } : { name: "start" });
  return (
    <>
      <div className="top">
        <h1>{into ? t("new.titleInto", { name: existing?.name ?? "" }) : t("new.title")}</h1>
        <span className="grow" />
        <button className="btn quiet" onClick={cancel}>{into ? t("common.back") : t("common.cancel")}</button>
      </div>
      <div className="bd">
        <div className="wz" style={{ gridTemplateColumns: "minmax(0,560px)", justifyContent: "center" }}>
          <div>
            {!into && (
              <>
                <div className="fld"><label htmlFor="pname">{t("new.name")}</label>
                  <input id="pname" ref={nameRef} className="inp" value={name} placeholder={t("new.defaultName")} onChange={(e) => setName(e.target.value)} /></div>
                <div className="fld"><label htmlFor="ptz">{t("new.timezone")}</label><TimeZoneSelect id="ptz" value={tz} onChange={setTz} /><small>{t("new.timezone.hint")}</small></div>
              </>
            )}
            <div
              className={`drop ${over ? "over" : ""}`}
              style={{ marginTop: 6 }}
              onDragOver={(e) => { e.preventDefault(); setOver(true); }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => {
                e.preventDefault(); setOver(false);
                const files = [...e.dataTransfer.files].map((f) => (f as File & { path?: string }).path ?? `C:\\Data\\${f.name}`);
                void startFiles(files);
              }}
            >
              <Icon n="file" size={22} />
              <p>{t("new.drop")}</p>
              <p className="row wrap" style={{ justifyContent: "center" }}>
                <button className="btn pri" disabled={busy} onClick={() => void choose()}>{t("new.pickFiles")}</button>
                <button className="btn" disabled={busy} onClick={() => setStage("db")}><Icon n="db" />{t("new.connectDb")}</button>
              </p>
            </div>
            <p className="mut sm" style={{ marginTop: 14 }}>{t("new.hint")}</p>
          </div>
        </div>
      </div>
    </>
  );
}

/** Что сказать человеку после подключения: сколько таблиц и что изучение будет позже. */
export function connectedText(list: Source[]): string {
  const dbs = list.filter((x) => x.kind !== "file");
  const parts = dbs.map((x) => tp("connected.db", x.tables));
  if (list.some((x) => x.kind === "file")) parts.push(t("connected.file"));
  return parts.join(" ");
}

// ---------------------------------------------------------------- мастер чтения файла
export function FileWizard({ project, ensure, path, left, onDone, onSkip, onOther }: { project: string; ensure: () => Promise<string | null>; path: string; left: number; onDone: (s: Source) => void; onSkip: () => void; onOther: (p: string) => void }) {
  const pickOther = async () => { try { const [p] = await pickFiles("data", false); if (p) onOther(p); } catch (e) { handleError(e); } };
  const [opts, setOpts] = useState<{ sheet?: string; headerRow?: number; encoding?: string; delimiter?: string; decimal?: "," | "." }>({});
  const [data, setData] = useState<FileInspect | null>(null);
  const [error, setError] = useState<RpcError | null>(null);
  const [cols, setCols] = useState<FileInspect["columns"]>([]);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const reAnswers = useRef<Record<string, string>>({}); // ответы, которые меняют сами колонки: по ним служба осматривает файл заново
  const [resetNote, setResetNote] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let dead = false;
    setError(null);
    void call("file.inspect", { path, ...opts, ...(Object.keys(reAnswers.current).length ? { answers: reAnswers.current } : {}) })
      .then((d) => { if (!dead) { setData(d); setCols(d.columns); } })
      .catch((e) => { if (!dead) setError(toRpcError(e)); });
    return () => { dead = true; };
  }, [path, opts, tick]);

  // ответ меняет колонки: осматриваем файл заново и показываем новый вид; правки человека остаются у колонок, которые не изменились.
  // Номер осмотра: медленный ответ службы не затирает более свежий; ответы и вид берём из ссылок, а не из замыканий, чтобы быстрые щелчки подряд не терялись.
  const seq = useRef(latestOnly());
  const dataRef = useRef<FileInspect | null>(null); dataRef.current = data;
  const colsRef = useRef(cols); colsRef.current = cols;
  const answersRef = useRef(answers); answersRef.current = answers;
  const reinspect = async (next: Record<string, string>, why?: string) => {
    const cur = dataRef.current;
    if (!cur) return;
    const mine = seq.current.next();
    reAnswers.current = next;
    try {
      const d = await call("file.inspect", { path, ...opts, answers: next });
      if (!seq.current.isCurrent(mine)) return; // пока шёл осмотр, человек ответил ещё раз: этот вид уже не нужен
      const base = dataRef.current ?? cur;
      // колонка остаётся той же, если её исходное имя есть и в новом осмотре: правки человека (имя, тип, «брать») переносим
      const edits = new Map<string, FileInspect["columns"][number]>();
      const lost: string[] = [];
      colsRef.current.forEach((c, k) => {
        const orig = base.columns[k];
        if (!orig || JSON.stringify(c) === JSON.stringify(orig)) return;
        if (d.columns.some((x) => x.name === orig.name)) edits.set(orig.name, c); else lost.push(`«${c.name}»`);
      });
      const nextCols = d.columns.map((c) => edits.get(c.name) ?? c);
      colsRef.current = nextCols; dataRef.current = d;
      setCols(nextCols);
      setData(d);
      setResetNote(lost.length ? t("wiz.reset", { names: lost.join(", ") }) : why ?? null);
    } catch (e) { if (seq.current.isCurrent(mine)) setError(toRpcError(e)); }
  };
  const answer = (id: string, choice: string) => {
    const next = { ...answersRef.current, [id]: choice };
    answersRef.current = next;
    setAnswers(next);
    // ответ меняет колонки (reinspect) или то, что загрузится (есть loaded): смотрим файл заново
    const cur = dataRef.current;
    if (cur?.issues.find((i) => i.id === id)?.reinspect || cur?.loaded !== undefined) void reinspect(next);
  };
  const edited = !!data && (Object.keys(answers).length > 0 || Object.keys(opts).length > 0 || JSON.stringify(cols) !== JSON.stringify(data.columns));
  useEffect(() => { set({ wizardDirty: edited }); }, [edited]);
  if (error) return (
    <Shell title={t("wiz.title")}>
      <ErrorBox error={error} onRetry={() => setTick((x) => x + 1)}><button className="btn" onClick={() => void pickOther()}>{t("wiz.otherFile")}</button><button className="btn" onClick={onSkip}>{t("wiz.skip")}</button></ErrorBox>
    </Shell>
  );
  if (!data) return <Shell title={t("wiz.title")}><Skeleton lines={5} /><SlowNote /></Shell>;
  const csv = data.sheets.length === 0;
  // колонки, у которых есть обязательный вопрос без ответа: их ячейки остаются как в файле
  const waiting = new Set(data.issues.filter((i) => i.required && i.choices && !answers[i.id] && i.column).map((i) => data.columns.findIndex((c) => c.name === i.column)).filter((k) => k >= 0));
  const unresolved = data.issues.filter((i) => i.required && i.choices && !answers[i.id]);
  const jump = (id: string) => {
    const el = document.getElementById(`issue-${id}`);
    if (!el) return;
    setFlash(id);
    el.scrollIntoView({ block: "start" }); // к началу карточки: текст вопроса остаётся на виду
    (el.querySelector("button[role=radio]") as HTMLElement | null)?.focus({ preventScroll: true });
    setTimeout(() => setFlash(null), 2500);
  };
  const submit = async () => {
    // без ответа на обязательные вопросы чтение может изменить число или потерять строки: ведём к первому такому вопросу
    if (unresolved.length > 0) { setTried(true); jump(unresolved[0]!.id); return; }
    setBusy(true);
    try {
      const proj = project || (await ensure());
      if (!proj) return;
      const s = await call("file.import", {
        project: proj, path: data.path, name: data.name, sheet: data.sheet, headerRow: data.headerRow,
        encoding: data.encoding, delimiter: data.delimiter, decimal: data.decimal, columns: cols, answers, ...(data.view ? { view: data.view } : {}),
      });
      onDone(s);
    } catch (e) {
      const rpc = toRpcError(e) as RpcError & { detail?: string };
      // служба отказала: нужен ответ на вопрос, id вопроса в detail
      if (rpc.code === "needs_answer" && rpc.detail) { setTried(true); jump(rpc.detail); }
      else if (rpc.code === "conflict") { void reinspect(answers, t("wiz.conflict")); }
      else if (rpc.code === "bad_file" || rpc.code === "file_missing") setError(rpc);
      else handleError(e);
    } finally { setBusy(false); }
  };
  return (
    <Shell title={t("wiz.title")} sub={`${data.name}${left > 0 ? ` · ${tp("wiz.more", left)}` : ""}`}>
      <div className="fgrid">
        {!csv && (
          <div className="fld"><label htmlFor="w-sheet">{t("wiz.sheet")}</label>
            <select id="w-sheet" className="inp" value={data.sheet ?? ""} onChange={(e) => setOpts({ ...opts, sheet: e.target.value })}>
              {data.sheets.map((s) => <option key={s}>{s}</option>)}
            </select></div>
        )}
        <div className="fld"><label htmlFor="w-head">{t("wiz.header")}</label>
          <input id="w-head" className="inp" type="number" min={0} value={data.headerRow} onChange={(e) => setOpts({ ...opts, headerRow: Math.max(0, Number(e.target.value) || 0) })} />
          <small className="mut">{t("wiz.header.hint")}</small></div>
        {csv && (
          <>
            <div className="fld"><label htmlFor="w-enc">{t("wiz.encoding")}</label>
              <select id="w-enc" className="inp" value={data.encoding} onChange={(e) => setOpts({ ...opts, encoding: e.target.value })}>
                {["utf-8", "windows-1251", "utf-16"].map((x) => <option key={x}>{x}</option>)}</select></div>
            <div className="fld"><label htmlFor="w-del">{t("wiz.delimiter")}</label>
              <select id="w-del" className="inp" value={data.delimiter} onChange={(e) => setOpts({ ...opts, delimiter: e.target.value })}>
                {[";", ",", "\t", "|"].map((x) => <option key={x} value={x}>{x === "\t" ? t("wiz.tab") : x}</option>)}</select></div>
            <div className="fld"><label htmlFor="w-dec">{t("wiz.decimal")}</label>
              <select id="w-dec" className="inp" value={data.decimal} onChange={(e) => setOpts({ ...opts, decimal: e.target.value as "," | "." })}>
                <option value=",">{t("wiz.decimal.comma")}</option><option value=".">{t("wiz.decimal.dot")}</option></select></div>
          </>
        )}
      </div>
      {resetNote && <p className="note warning" role="status"><Icon n="warning" /><span>{resetNote}</span></p>}
      <h2 className="s">{t("wiz.columns")}</h2>
      <div className="scroll"><table>
        <thead><tr><th>{t("wiz.take")}</th><th>{t("wiz.colName")}</th><th>{t("wiz.colType")}</th></tr></thead>
        <tbody>{cols.map((c, i) => (
          <tr key={i}>
            <td><input type="checkbox" aria-label={`${t("wiz.take")}: ${c.name}`} checked={c.include} onChange={(e) => setCols(cols.map((x, k) => (k === i ? { ...x, include: e.target.checked } : x)))} /></td>
            <td><input className="inp" title={c.name} aria-label={t("wiz.colName")} value={c.name} onChange={(e) => setCols(cols.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)))} /></td>
            <td><select className="inp" aria-label={`${t("wiz.colType")}: ${c.name}`} value={c.type} onChange={(e) => setCols(cols.map((x, k) => (k === i ? { ...x, type: e.target.value as ColumnType } : x)))}>
              {TYPES.map((x) => <option key={x} value={x}>{t(`type.${x}` as never)}</option>)}</select></td>
          </tr>))}</tbody>
      </table></div>
      <h2 className="s">{t("wiz.preview")}{data.rows != null ? ` · ${tp("common.rows", data.rows)}` : ""}</h2>
      <FilePreview data={data} cols={cols} waiting={waiting} />
      <h2 className="s">{t("wiz.oddities")}</h2>
      {data.issues.length === 0 ? <p className="mut">{t("wiz.noOddities")}</p> : (
        <ul>{data.issues.map((i) => (
          <li key={i.id} id={`issue-${i.id}`} className={`note ${!i.choices ? "not_checked" : answers[i.id] || !i.required ? "warning" : "blocked"}`} style={{ marginTop: 8, scrollMarginTop: 12, outline: flash === i.id ? "2px solid var(--acc)" : undefined }}>
            <Icon n={i.choices ? "warning" : "eye"} />
            <div className="grow">
              <p>{i.message}{i.column ? <span className="mut"> · {i.column}</span> : null}</p>
              <p className="sm mut">{!i.choices ? t("wiz.q.info") : i.required ? (answers[i.id] ? t("wiz.q.answered") : t("wiz.q.required")) : t("wiz.q.optional")}</p>
              {i.choices && <div className="mt" role="radiogroup" aria-label={i.message} onKeyDown={radioKeys} style={{ display: "grid", gap: 6 }}>{i.choices.map((c) => (
                <button key={c.id} role="radio" aria-checked={answers[i.id] === c.id} className="btn" style={{ height: "auto", padding: "6px 12px", whiteSpace: "normal", justifyContent: "flex-start", flexWrap: "wrap", ...(answers[i.id] === c.id ? { boxShadow: "inset 0 0 0 1.5px var(--acc)", background: "var(--sel)" } : {}) }} onClick={() => answer(i.id, c.id)}>
                  <span>{c.label}</span>{c.example && <span className="mut sm" style={{ flexBasis: "100%", fontWeight: 400 }}>{t("wiz.example")} {c.example}</span>}
                </button>))}</div>}
            </div>
          </li>))}</ul>
      )}
      <div className="row wrap mt2">
        <button className="btn pri" disabled={busy || !cols.some((c) => c.include)} onClick={() => void submit()}>{busy ? t("common.wait") : t("wiz.add")}</button>
        <button className="btn" onClick={onSkip}>{t("wiz.skip")}</button>
        {unresolved.length > 0 && <span className={tried ? "sm b6" : "mut sm"} role={tried ? "alert" : undefined} style={tried ? { color: "var(--bad)" } : undefined}>{tp("wiz.unanswered", unresolved.length)}{tried ? `. ${t("wiz.answerFirst")}` : ""}</span>}
      </div>
      {busy && <SlowNote />}
    </Shell>
  );
}

// ---------------------------------------------------------------- подключение базы
function DbForm({ project, onBack, onConnected, onKeep, ensure }: { project: string; onBack: () => void; onConnected: (s: Source) => void; onKeep: () => void; ensure: () => Promise<string | null> }) {
  const [pg, setPg] = useState<PgConfig>({ host: "", port: 5432, database: "", user: "", ssl: "prefer" });
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [testing, setTesting] = useState(false);
  const [report, setReport] = useState<TestReport | null>(null);
  const [trust, setTrust] = useState<Record<string, boolean>>({});
  const [accept, setAccept] = useState(false);
  const [sel, setSel] = useState<Record<string, boolean>>({});
  const [q, setQ] = useState("");
  const [connecting, setConnecting] = useState(false);
  const [showSql, setShowSql] = useState(false);

  const test = async (cfg = pg) => {
    setTesting(true); setReport(null);
    try {
      const r = await call("source.test", { pg: cfg, password });
      setReport(r);
      if (r.ok) setSel(Object.fromEntries(r.tables.map((x) => [x.name, true])));
    } catch (e) { setReport({ ok: false, error: toRpcError(e), readOnly: "unknown", warnings: [], extensions: [], tables: [] }); }
    finally { setTesting(false); }
  };
  const roOk = report?.readOnly === "yes" || accept;
  const tables = (report?.tables ?? []).filter((x) => x.name.toLowerCase().includes(q.toLowerCase()));
  const chosen = Object.entries(sel).filter(([, v]) => v).map(([k]) => k);
  const connect = async () => {
    setConnecting(true);
    let p = project;
    try {
      // проект нужен только теперь: проверка подключения прошла без него
      p = project || (await ensure()) || "";
      if (!p) return;
      const s = await call("source.connect", {
        project: p, name: name.trim() || pg.database || pg.host, pg, password, tables: chosen,
        trustExtensions: Object.entries(trust).filter(([, v]) => v).map(([k]) => k), acceptWarnings: accept,
      });
      onConnected(s);
    } catch (e) {
      // проект остаётся; открываем его на экране источников с понятной ошибкой
      const rpc = toRpcError(e);
      const text = errorText(rpc);
      if (p) {
        onKeep();
        try { putProject(await call("project.get", { project: p })); } catch { /* проект уже в окне */ }
        forceGo({ name: "sources" });
      }
      toast(`${text.title}${text.hint ? `. ${text.hint}` : ""}`, "error");
    } finally { setConnecting(false); }
  };
  useEffect(() => { set({ wizardDirty: password !== "" || pg.database !== "" }); }, [password, pg.database]);
  const err = report?.error;
  // строка postgresql://… целиком: части уходят в поля, пароль сразу в поле пароля; в строке он не остаётся
  const [url, setUrl] = useState("");
  const [urlSeen, setUrlSeen] = useState(false); // человек закончил ввод строки: непонятную строку объясняем после этого, а не посреди набора
  const [pwMoved, setPwMoved] = useState(false);
  const urlBad = url.trim() !== "" && urlSeen && !parsePgUrl(url);
  const onUrl = (v: string) => {
    const r = parsePgUrl(v);
    if (!r) { setUrl(v); setPwMoved(false); return; }
    setPg((cur) => ({ ...cur, ...r.pg }));
    if (r.password !== null) { setPassword(r.password); setPwMoved(true); } else setPwMoved(false);
    setUrl(r.shown);
  };
  const steps: { dot: "ok" | "bad" | "warn" | "no"; title: string; text: string }[] = [
    { dot: testing ? "no" : report ? (report.ok ? "ok" : "bad") : "no", title: t("db.step.server"), text: report?.ok ? (report.server ?? "") : err ? errorText(err).title : "" },
    { dot: report?.ok ? (report.readOnly === "yes" ? "ok" : report.readOnly === "no" ? "bad" : "warn") : "no", title: t("db.step.readonly"), text: report?.ok ? (report.readOnly === "yes" ? t("db.step.readonly.yes") : report.readOnly === "no" ? t("db.rw.title") : t("db.ro.unknown.title")) : "" },
    { dot: report?.ok ? "ok" : "no", title: t("db.step.tables"), text: report?.ok ? t("db.step.tables.found", { n: report.tables.length }) : "" },
  ];
  return (
    <>
      <div className="top"><h1>{t("db.newSource")}</h1><span className="grow" /><button className="btn quiet" onClick={onBack}>{t("common.cancel")}</button></div>
      <div className="bd">
        <div className="wz">
          <div>
            <h2 className="big">{t("db.title")}</h2>
            <p className="mut" style={{ marginTop: 4 }}>{t("db.lead")}</p>
            <form onSubmit={(e) => { e.preventDefault(); void test(); }}>
              <div className="fgrid" style={{ gridTemplateColumns: "repeat(4,minmax(0,1fr))", margin: "16px 0 18px" }}>
                <div className="fld" style={{ gridColumn: "span 3" }}><label htmlFor="db-host">{t("db.host")}</label><input id="db-host" className="inp" placeholder="db.local" autoComplete="off" spellCheck={false} value={pg.host} onChange={(e) => setPg({ ...pg, host: e.target.value })} required /></div>
                <div className="fld"><label htmlFor="db-port">{t("db.port")}</label><input id="db-port" className="inp" type="number" value={pg.port} onChange={(e) => setPg({ ...pg, port: Number(e.target.value) })} required /></div>
                <div className="fld" style={{ gridColumn: "span 2" }}><label htmlFor="db-name">{t("db.database")}</label><input id="db-name" className="inp" value={pg.database} aria-invalid={err?.code === "pg_other"} onChange={(e) => setPg({ ...pg, database: e.target.value })} required /></div>
                <div className="fld" style={{ gridColumn: "span 2" }}><label htmlFor="db-user">{t("db.user")}</label><input id="db-user" className="inp" placeholder="analyst_ro" autoComplete="off" spellCheck={false} value={pg.user} onChange={(e) => setPg({ ...pg, user: e.target.value })} required /></div>
                <div className="fld" style={{ gridColumn: "span 2" }}><label htmlFor="db-pass">{t("db.password")}</label><input id="db-pass" className="inp" type="password" autoComplete="off" value={password} aria-invalid={err?.code === "pg_auth"} onChange={(e) => setPassword(e.target.value)} /><small>{t("db.password.hint")}</small></div>
                <div className="fld" style={{ gridColumn: "span 2" }}><label htmlFor="db-ssl">{t("db.ssl")}</label>
                  <select id="db-ssl" className="inp" value={pg.ssl} onChange={(e) => setPg({ ...pg, ssl: e.target.value as PgConfig["ssl"] })}>
                    {(["disable", "prefer", "require", "verify-full"] as const).map((x) => <option key={x} value={x}>{t(`ssl.${x}` as never)}</option>)}</select></div>
              </div>
              <div className="fld" style={{ marginBottom: 18 }}>
                <label htmlFor="db-url">{t("db.url")} <span className="mut" style={{ fontWeight: 400 }}>· {t("db.url.optional")}</span></label>
                <input id="db-url" className="inp" style={{ fontFamily: "var(--mono)", fontSize: "var(--f12)" }} value={url} placeholder="postgresql://user:password@host:5432/database" autoComplete="off" spellCheck={false}
                  aria-invalid={urlBad || undefined} aria-describedby={urlBad ? "db-url-bad" : pwMoved ? "db-url-moved" : undefined}
                  onChange={(e) => { setUrlSeen(false); onUrl(e.target.value); }} onBlur={() => setUrlSeen(true)}
                  onPaste={(e) => { const v = e.clipboardData.getData("text"); setUrlSeen(true); if (parsePgUrl(v)) { e.preventDefault(); onUrl(v); } }} />
                {urlBad && <small id="db-url-bad" role="status" style={{ color: "var(--bad)" }}>{t("db.url.bad")}</small>}
                {pwMoved && <small id="db-url-moved" role="status">{t("db.url.moved")}</small>}
              </div>
              <div className="row wrap">
                <button type="submit" className="btn pri" disabled={testing}>{testing ? t("db.testing") : t("db.test")}</button>
                <button type="button" className="btn quiet" onClick={onBack}>{t("common.back")}</button>
              </div>
            </form>
            {err && (
              <div className="mt2">
                <ErrorBox error={err} onRetry={() => void test()}>
                  {err.code === "pg_ssl" && <button className="btn" onClick={() => { const n = { ...pg, ssl: "require" as const }; setPg(n); void test(n); }}>{t("db.enableSsl")}</button>}
                  {err.code === "pg_auth" && <button className="btn" onClick={() => document.getElementById("db-pass")?.focus()}>{t("db.fixPassword")}</button>}
                </ErrorBox>
                <p className="mut sm mt">{errorText(err).title === err.message ? "" : err.message}</p>
                {err.code === "pg_network" && pg.host.trim() !== "" && pg.host.trim().toLowerCase() === pg.user.trim().toLowerCase() && <p className="note warning" role="status"><Icon n="warning" /><span>{t("db.swapped")}</span></p>}
              </div>
            )}
            {report?.ok && (
              <div className="mt2">
                <div className="note clean"><Icon n="clean" cls="clean" /><p>{t("db.ok", { server: report.server ?? "" })} {report.readOnly === "yes" ? t("db.readonly.yes") : report.readOnly === "no" ? "" : t("db.readonly.unknown")}</p></div>
                {report.readOnly !== "yes" && (
                  <div className="note warning">
                    <Icon n="warning" />
                    <div className="grow">
                      <p><b>{report.readOnly === "no" ? t("db.rw.title") : t("db.ro.unknown.title")}</b></p>
                      {report.warnings.map((w, i) => <p key={i} className="sm">{w}</p>)}
                      {report.safeRoleSql && <p className="mt"><button className="lnk" onClick={() => setShowSql(true)}>{t("db.safeRole")}</button></p>}
                      <label className="chk1 mt"><input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} /><span>{t("db.accept")}</span></label>
                    </div>
                  </div>
                )}
                {report.extensions.length > 0 && (
                  <>
                    <h2 className="s">{t("db.ext")}</h2>
                    <p className="mut sm">{t("db.ext.lead")}</p>
                    <ul className="list mt">{report.extensions.map((x) => (
                      <li key={x.name} className="li">
                        <Dot state={x.trusted ? "clean" : "warning"} />
                        <span className="grow"><b>{x.name}</b><br /><span className="mut sm">{x.trusted ? t("db.ext.trusted") : t("db.ext.untrusted")}</span></span>
                        {!x.trusted && <label className="row"><input type="checkbox" checked={!!trust[x.name]} onChange={(e) => setTrust({ ...trust, [x.name]: e.target.checked })} />{t("db.ext.allow")}</label>}
                      </li>))}</ul>
                  </>
                )}
                <h2 className="s">{t("db.tables")}</h2>
                <p className="mut sm" style={{ marginBottom: 8 }}>{t("db.tables.lazy")}</p>
                {report.tables.some((x) => x.access === false) && (() => {
                  const open_ = report.tables.filter((x) => x.access !== false).length;
                  return (
                    <div className="note warning" role="status" style={{ marginTop: 0, marginBottom: 10 }}>
                      <Icon n="lock" />
                      <div className="grow"><p><b>{t("np.access.summary", { n: open_, m: report.tables.length })}</b></p><p className="sm">{t("np.access.text")}</p></div>
                    </div>
                  );
                })()}
                <div className="row wrap">
                  <input className="inp" style={{ maxWidth: 240 }} aria-label={t("db.tables.search")} placeholder={t("db.tables.search")} value={q} onChange={(e) => setQ(e.target.value)} />
                  <button className="btn" onClick={() => setSel(Object.fromEntries(report.tables.map((x) => [x.name, true])))}>{t("db.tables.all")}</button>
                  <button className="btn" onClick={() => setSel({})}>{t("db.tables.none")}</button>
                  <span className="mut sm">{t("db.tables.count", { n: chosen.length, total: report.tables.length })}</span>
                </div>
                {tables.length === 0 ? <div className="mt"><Empty title={t("db.tables.empty")} /></div> : (
                  <ul className="list mt" style={{ maxHeight: 260, overflow: "auto" }}>{tables.map((x) => (
                    <li key={x.name} className="li">
                      <label className="row grow"><input type="checkbox" checked={!!sel[x.name]} onChange={(e) => setSel({ ...sel, [x.name]: e.target.checked })} /><span><b>{x.name}</b>{x.comment && <span className="mut sm"> · {x.comment}</span>}</span></label>
                      {x.access === false && <span className="stat" style={{ color: "var(--warn)" }}><Icon n="lock" />{t("np.noAccess")}</span>}
                      {x.rows != null && <span className="mut sm num">{tp("common.rows", x.rows)}</span>}
                    </li>))}</ul>
                )}
                <div className="fld mt2" style={{ maxWidth: 420 }}><label htmlFor="db-sname">{t("db.sourceName")}</label><input id="db-sname" className="inp" value={name} placeholder={pg.database} onChange={(e) => setName(e.target.value)} /></div>
                <button className="btn pri" disabled={connecting || chosen.length === 0 || !roOk} onClick={() => void connect()}>{connecting ? t("common.wait") : t("db.connect")}</button>
                {!roOk && <span className="mut sm" style={{ marginLeft: 10 }}>{t("db.needAccept")}</span>}
              </div>
            )}
          </div>
          <div>
            <h2 className="t">{t("db.steps.title")}</h2>
            <ol className="pt w" aria-live="polite">
              {steps.map((st, i) => (
                <li key={i}>
                  <i style={st.dot === "ok" ? { background: "var(--ok)", boxShadow: "0 0 0 2.5px var(--pane)" } : st.dot === "bad" ? { background: "var(--bad)", boxShadow: "0 0 0 2.5px var(--pane)" } : st.dot === "warn" ? { background: "var(--warn)", boxShadow: "0 0 0 2.5px var(--pane)" } : testing && i === 0 ? { background: "var(--acc)", boxShadow: "0 0 0 2.5px var(--pane)" } : undefined} />
                  <span className={st.dot === "no" && !testing ? "mut" : ""}>{st.title}</span>
                  {st.text && <div className="m1">{st.text}</div>}
                </li>
              ))}
              <li className="src"><i style={report?.ok ? undefined : { background: "var(--line2)" }} /><span className={report?.ok ? "" : "mut"}>{t("db.step.ready")}</span></li>
            </ol>
            <p className="mut sm" style={{ marginTop: 6 }}>{t("db.password.safe")}</p>
            {testing && <div className="mt" aria-live="polite"><Skeleton lines={2} /></div>}
          </div>
        </div>
      </div>
      {showSql && report?.safeRoleSql && (
        <Dialog title={t("db.safeRole")} onClose={() => setShowSql(false)} footer={<><button className="btn" onClick={() => { void navigator.clipboard?.writeText(report.safeRoleSql!); toast(t("common.copied")); }}>{t("common.copy")}</button><button className="btn pri" onClick={() => setShowSql(false)}>{t("common.close")}</button></>}>
          <p className="mut sm" style={{ marginBottom: 8 }}>{t("db.safeRole.lead")}</p>
          <pre>{report.safeRoleSql}</pre>
        </Dialog>
      )}
    </>
  );
}

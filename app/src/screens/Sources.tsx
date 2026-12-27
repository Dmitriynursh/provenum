import { NoticeCard } from "../ui/Notice";
import { useCallback, useEffect, useRef, useState } from "react";
import { call, onEvent, pickFiles, toRpcError } from "../api/client";
import type { RpcError, SendLevel, Source, TableInfo } from "../api/types";
import { t, tp } from "../i18n";
import { formatCount, formatDate } from "../lib/format";
import { getLang } from "../i18n";
import { go, handleError, putAnalysis, putProject, toast, waitJob } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { SourceBadge, Dialog, Dot, Empty, ErrorBox, Icon, MoreMenu, Skeleton, radioKeys } from "../ui/kit";
import { latestOnly } from "../lib/lazy";
import { SourceTables, type TableActions } from "./SourceTables";
import { GrantDialog, setFavorite } from "../ui/TablePicker";
import { selectSql } from "../lib/pick";
import { BuildDialog } from "./BuildDashboard";
import { RowsDialog } from "./TableRows";
import { Frame } from "./Frame";

const LEVELS: SendLevel[] = [1, 2, 3];

/** Пароль заново или другая учётная запись той же базы. account — человек пришёл сменить логин. */
export function PasswordDialog({ project, source, account = false, onClose }: { project: string; source: Source; account?: boolean; onClose: () => void }) {
  const [pw, setPw] = useState("");
  const [user, setUser] = useState(source.pg?.user ?? "");
  const [warn, setWarn] = useState<string | null>(null); // учётная запись умеет писать: нужно согласие
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    try { await call("source.password", { project, source: source.id, password: pw, ...(user.trim() && user.trim() !== source.pg?.user ? { user: user.trim() } : {}), ...(warn ? { acceptWarnings: true } : {}) }); putProject(await call("project.get", { project })); toast(t(account ? "sources.account.ok" : "sources.password.ok"), "ok"); onClose(); }
    catch (e) { const x = e as { code?: string; message?: string }; if (x?.code === "warnings_not_accepted") setWarn(x.message ?? ""); else handleError(e); } finally { setBusy(false); }
  };
  return (
    <Dialog title={t(account ? "sources.account.title" : "sources.password.title", { name: source.name })} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{t("common.cancel")}</button><button className="btn pri" disabled={!pw || !user.trim() || busy} onClick={() => void submit()}>{t(warn ? "sources.account.anyway" : "common.save")}</button></>}>
      <p className="mut sm">{account ? `${t("sources.account.text")} ` : ""}{t("sources.password.text")}</p>
      {warn && <p className="note warning" role="alert"><Icon n="warning" /><span>{warn}</span></p>}
      <form className="fld mt" onSubmit={(e) => { e.preventDefault(); if (pw && user.trim()) void submit(); }}>
        <label htmlFor="sp-user">{t("db.user")}</label>
        <input id="sp-user" className="inp" autoComplete="off" spellCheck={false} autoFocus={account} value={user} onChange={(e) => { setUser(e.target.value); setWarn(null); }} style={{ marginBottom: 12 }} />
        <label htmlFor="sp-pw">{t("db.password")}</label>
        <input id="sp-pw" className="inp" type="password" autoComplete="off" autoFocus={!account} value={pw} onChange={(e) => setPw(e.target.value)} />
      </form>
    </Dialog>
  );
}

/** Правая панель: уровень, что видит модель (настоящий текст из source.preview) и пределы запроса. */
function SeesPanel({ project, source }: { project: string; source: Source }) {
  const [limits, setLimits] = useState(source.limits);
  const [prev, setPrev] = useState<{ schema: string; result: string | null } | RpcError | null>(null);
  useEffect(() => { setLimits(source.limits); }, [source.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let dead = false;
    setPrev(null);
    call("source.preview", { project, source: source.id, level: source.level, hidden: source.hidden })
      .then((r) => { if (!dead) setPrev(r); }).catch((e) => { if (!dead) setPrev(toRpcError(e)); });
    return () => { dead = true; };
  }, [project, source.id, source.level, source.hidden.join("|")]); // eslint-disable-line react-hooks/exhaustive-deps
  const update = async (patch: { level?: SendLevel; limits?: Source["limits"] }) => {
    try { await call("source.update", { project, source: source.id, ...patch }); putProject(await call("project.get", { project })); } catch (e) { handleError(e); }
  };
  return (
    <>
      <h2 className="t">{t("sources.sees.label")}</h2>
      <div className="lv" role="radiogroup" aria-label={t("sources.sees.label")} onKeyDown={radioKeys}>
        {LEVELS.map((l) => (
          <button key={l} role="radio" aria-checked={source.level === l} title={t(`level.${l}.text` as never)} onClick={() => void update({ level: l })}>
            <b>{t(`level.${l}.name` as never)}</b><span className="sm mut">{t(`level.${l}.hint` as never)}</span>
          </button>
        ))}
      </div>
      <p className="sm mut" style={{ marginBottom: 10 }}>{t(`level.${source.level}.text` as never)}</p>
      <div className="send" aria-live="polite">
        <header><Icon n="eye" /><b style={{ fontWeight: 500 }}>{t("sources.example")}</b></header>
        {prev === null ? <div style={{ padding: 12 }}><Skeleton lines={3} /></div>
          : "code" in prev ? <div style={{ padding: 12 }}><ErrorBox error={prev} /></div>
          : <pre className="code" style={{ margin: 0, borderRadius: 0 }}>{prev.schema}{prev.result ? `\n\n${prev.result}` : ""}</pre>}
      </div>
      <p className="mut sm" style={{ marginTop: 10 }}>{t("sources.example.note")} <button className="lnk" onClick={() => go({ name: "journal" })}>{t("nav.journal")}</button></p>
      <h2 className="t" style={{ marginTop: 26 }}>{t("sources.limits.title")}</h2>
      <form onSubmit={(e) => { e.preventDefault(); void update({ limits }); }}>
        <div className="row"><label className="grow mut" htmlFor="lm-s">{t("sources.limits.seconds")}</label><input id="lm-s" className="inp" style={{ width: 110 }} inputMode="numeric" value={formatCount(limits.seconds, getLang())} onChange={(e) => setLimits({ ...limits, seconds: Number(e.target.value.replace(/\D/g, "")) })} /></div>
        <div className="row" style={{ marginTop: 6 }}><label className="grow mut" htmlFor="lm-r">{t("sources.limits.rows")}</label><input id="lm-r" className="inp" style={{ width: 110 }} inputMode="numeric" value={formatCount(limits.rows, getLang())} onChange={(e) => setLimits({ ...limits, rows: Number(e.target.value.replace(/\D/g, "")) })} /></div>
        <p style={{ marginTop: 8 }}><button className="btn" type="submit" disabled={limits.seconds === source.limits.seconds && limits.rows === source.limits.rows}>{t("common.save")}</button></p>
      </form>
    </>
  );
}

/** Какой источник открыт в проекте последним: при возврате на экран показываем его. */
const lastSource = new Map<string, string>();
/** Первым открываем источник, где больше всего данных, а не справочник. */
const biggest = (list: Source[]): string | null => [...list].sort((a, b) => (b.file?.rows ?? b.tables * 1000) - (a.file?.rows ?? a.tables * 1000))[0]?.id ?? null;

export function Sources() {
  const project = useStore((s) => s.project)!;
  const lang = getLang();
  const [selected, setSelected] = useState<string | null>(lastSource.get(project.path) ?? biggest(project.sources));
  const [pw, setPw] = useState<Source | null>(null);
  const [acc, setAcc] = useState<Source | null>(null);
  const [rm, setRm] = useState<Source | null>(null);
  const [diff, setDiff] = useState<{ source: Source; differences: string[]; path: string; applied: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [grant, setGrant] = useState<string | null>(null);
  const [rowsOf, setRowsOf] = useState<{ source: string; table: string } | null>(null);
  const [buildOf, setBuildOf] = useState<{ source: string; table: string } | null>(null);
  const configured = useStore((s) => s.info?.model.configured);
  const demoLoading = useStore((s) => s.demoJob !== null);
  const cur = project.sources.find((s) => s.id === selected) ?? project.sources[0];
  const [tables, setTables] = useState<TableInfo[] | null>(null);
  const [learning, setLearning] = useState<Record<string, string>>({}); // таблица → ход изучения
  const jobs = useStore((s) => s.jobs);
  const jobOf = useRef<Record<string, string>>({}); // таблица → номер задания
  const seq = useRef(latestOnly());
  const curId = cur?.id;
  /** Прочитать таблицы источника заново: при смене источника с нуля, после изучения и по событию службы без мигания. */
  const loadTables = useCallback((quiet: boolean) => {
    if (!curId) return;
    if (!quiet) setTables(null);
    const mine = seq.current.next();
    void call("source.tables", { project: project.path, source: curId })
      .then((r) => { if (seq.current.isCurrent(mine)) setTables(r); })
      .catch((e) => { if (seq.current.isCurrent(mine)) { if (!quiet) { handleError(e); setTables([]); } } });
  }, [project.path, curId]);
  useEffect(() => { setLearning({}); jobOf.current = {}; loadTables(false); }, [loadTables]);
  // служба изучила таблицу (в том числе во время анализа): состояния в списке обновляются сами
  useEffect(() => onEvent((e) => { if (e.type === "knowledge.changed" && e.project === project.path && (!e.source || e.source === curId)) loadTables(true); }), [project.path, curId, loadTables]);
  // текст хода под таблицей: «Изучаю таблицу …» из job.progress
  useEffect(() => {
    setLearning((cur0) => {
      let changed = false;
      const next: Record<string, string> = {};
      for (const [name, text] of Object.entries(cur0)) {
        const j = jobs[jobOf.current[name] ?? ""];
        const txt = j?.text ?? text;
        if (txt !== text) changed = true;
        next[name] = txt;
      }
      return changed ? next : cur0;
    });
  }, [jobs]);
  /** Изучить указанную таблицу сейчас: ход виден под ней, после конца список читается заново. */
  const learn = async (name: string) => {
    if (!cur) return;
    const sid = cur.id;
    setLearning((c) => ({ ...c, [name]: t("lz.running") }));
    try {
      const { job } = await call("knowledge.scan", { project: project.path, source: sid, tables: [name] });
      jobOf.current[name] = job;
      await waitJob(job);
      const r = await call("source.tables", { project: project.path, source: sid });
      if (getState().project?.path === project.path) {
        setTables(r);
        putProject(await call("project.get", { project: project.path }));
        const st = r.find((x) => x.name === name)?.learned;
        if (st === "yes") toast(t("lz.done", { name }), "ok");
        else if (st === "partial") toast(t("lz.done.partial", { name }), "info");
        else toast(t("lz.failed", { name }), "error");
      }
    } catch (e) { handleError(e); toast(t("lz.failed", { name }), "error"); }
    finally { delete jobOf.current[name]; setLearning((c) => { const n = { ...c }; delete n[name]; return n; }); }
  };
  /** «Изучить заново»: все уже изученные таблицы источника. */
  const rescan = async (s: Source) => {
    setBusy(s.id);
    try {
      const { job } = await call("knowledge.scan", { project: project.path, source: s.id });
      await waitJob(job);
      putProject(await call("project.get", { project: project.path }));
      loadTables(true);
      toast(t("lz.rescan.done"), "ok");
    }
    catch (e) { handleError(e); } finally { setBusy(null); }
  };
  /** Источник не отвечал: проверяем состояние заново, ничего не изучая. */
  const recheck = async () => {
    if (!cur) return;
    // сначала настоящий запрос к источнику: ответил — служба снимает отметку «недоступен», и только потом читаем её
    try { setTables(await call("source.tables", { project: project.path, source: cur.id })); } catch (e) { handleError(e); }
    try { putProject(await call("project.get", { project: project.path })); } catch (e) { handleError(e); }
  };
  const toggleHidden = async (s: Source, key: string, visible: boolean) => {
    try { await call("source.update", { project: project.path, source: s.id, hidden: visible ? s.hidden.filter((h) => h !== key) : [...s.hidden, key] }); putProject(await call("project.get", { project: project.path })); loadTables(true); } catch (e) { handleError(e); }
  };
  /** Для окна все файлы проекта — один источник «local». */
  const refSource = (s: Source) => (s.kind === "file" ? "local" : s.id);
  const actions = (s: Source): TableActions => ({
    ask: (tb) => {
      if (!configured) toast(t("tb.ask.needModel"), "info");
      set({ ask: [{ source: refSource(s), name: tb.name }] });
      go({ name: "home" });
    },
    rows: (tb) => setRowsOf({ source: refSource(s), table: tb.name }),
    build: (tb) => setBuildOf({ source: refSource(s), table: tb.name }),
    // «Новый анализ»: один шаг с выборкой из таблицы (колонки перечислены, предел 1000), без запуска
    analysis: (tb) => void (async () => {
      try {
        const cols = tb.columns.filter((c) => !s.hidden.includes(`${tb.name}.${c.name}`)).map((c) => c.name);
        const a = await call("analysis.create", { project: project.path, title: t("tb.analysis.title", { name: tb.name }) });
        putAnalysis(await call("step.save", { project: project.path, analysis: a.id, step: { kind: "sql", title: t("tb.analysis.step", { name: tb.name }), sql: selectSql(tb.name, cols.length ? cols : ["*"]), source: refSource(s) } }));
        putProject(await call("project.get", { project: project.path }));
        go({ name: "analysis", id: a.id });
        toast(t("tb.analysis.made"), "ok");
      } catch (e) { handleError(e); }
    })(),
    grant: () => setGrant(s.id),
    fav: (key, on) => void setFavorite(refSource(s), key, on),
  });
  const anyLearned = (tables ?? []).some((x) => x.selected && x.learned !== "no");
  const replace = async (s: Source) => {
    try {
      const [p] = await pickFiles("data", false);
      if (!p) return;
      const r = await call("file.replace", { project: project.path, source: s.id, path: p });
      // форма изменилась: служба вернула только отличия, данные прежние, ждём согласия человека
      if (r.differences.length > 0) { setDiff({ source: s, differences: r.differences, path: p, applied: false }); return; }
      putProject(await call("project.get", { project: project.path }));
      toast(t("sources.replaced"), "ok");
    } catch (e) { handleError(e); }
  };
  const acceptReplace = async () => {
    if (!diff) return;
    try {
      await call("file.replace", { project: project.path, source: diff.source.id, path: diff.path, acceptChanges: true });
      putProject(await call("project.get", { project: project.path }));
      setDiff(null);
      toast(t("sources.replaced.changed"), "ok");
    } catch (e) { handleError(e); }
  };
  const remove = async (s: Source) => {
    try { putProject(await call("source.remove", { project: project.path, source: s.id })); setRm(null); toast(t("sources.removed")); } catch (e) { handleError(e); }
  };
  const dotFor = (s: Source): "clean" | "warning" | "blocked" | "not_checked" => (s.status === "ready" ? "clean" : s.status === "learning" ? "not_checked" : s.status === "needs_password" ? "warning" : "blocked");
  const head = (
    <div className="top">
      <h1>{t("sources.title")}</h1>
      <span className="mut">{tp("sources.sub", project.sources.length)}</span>
      <span className="grow" />
      <button className="btn pri" onClick={() => go({ name: "new", into: project.path })}><Icon n="plus" />{t("sources.add")}</button>
    </div>
  );
  if (project.sources.length === 0) {
    return (
      <>
        {head}
        <div className="bd">
          <NoticeCard />
          {project.demo && (project.notice || demoLoading) ? null : <Empty title={t("sources.empty.title")} text={t("sources.empty.text")}><button className="btn pri" onClick={() => go({ name: "new", into: project.path })}>{t("sources.add")}</button></Empty>}
        </div>
      </>
    );
  }
  return (
    <>
      <Frame head={head} cols="minmax(150px,min(252px,30%)) minmax(0,1fr)" asideKey="src" aside={cur ? <SeesPanel project={project.path} source={cur} /> : null}>
        <nav className="sl" aria-label={t("sources.title")}>
          {project.sources.map((s) => (
            <button key={s.id} className="it" aria-current={s.id === cur?.id ? "true" : undefined} onClick={() => { lastSource.set(project.path, s.id); setSelected(s.id); }}>
              <SourceBadge source={s} />
              <span style={{ minWidth: 0 }}><b className="t2" style={{ fontWeight: 500 }}>{s.name}</b><span className="mut sm t2">{s.statusText}{s.file ? ` · ${tp("common.rows", s.file.rows)}` : s.tables ? ` · ${tp("sources.tables", s.tables)}` : ""}</span></span>
              <Dot state={dotFor(s)} label={t(`source.${s.status}` as never)} />
            </button>
          ))}
        </nav>
        {cur && (
          <div>
            <NoticeCard />
            <div className="row" style={{ marginBottom: 14, alignItems: "flex-start" }}>
              <div className="grow">
                <b style={{ fontSize: "var(--f17)", fontWeight: 600, letterSpacing: "-.01em" }}>{cur.name}</b>
                <div className="mut">{cur.statusText}{cur.dataUntil ? ` · ${t("analysis.dataUntil", { date: formatDate(cur.dataUntil, lang) })}` : ""}</div>
              </div>
              {cur.status === "needs_password" && <button className="btn pri" onClick={() => setPw(cur)}>{t("sources.password.btn")}</button>}
              {cur.status === "unreachable" && <><button className="btn" onClick={() => void recheck()}>{t("sources.retry")}</button><button className="btn" onClick={() => setPw(cur)}>{t("sources.password.btn")}</button></>}
              {cur.status === "file_missing" && <button className="btn pri" onClick={() => void replace(cur)}>{t("sources.pickAgain")}</button>}
              {cur.status === "ready" && anyLearned && <button className="btn" title={t("lz.rescan.hint")} disabled={busy === cur.id} onClick={() => void rescan(cur)}><Icon n="stale" />{busy === cur.id ? t("common.wait") : t("sources.rescan")}</button>}
              {cur.kind === "file" && cur.status === "ready" && <button className="btn" onClick={() => void replace(cur)}><Icon n="stale" />{t("sources.replace")}</button>}
              <MoreMenu items={[...(cur.kind === "postgres" ? [{ label: t("sources.account.menu"), run: () => setAcc(cur) }] : []), { label: t("sources.remove.title", { name: cur.name }), run: () => setRm(cur), danger: true }]} />
            </div>
            {cur.readOnly !== "yes" && <p className="note warning"><Icon n="warning" /><span>{cur.readOnly === "no" ? t("sources.rw") : t("sources.rw.unknown")}</span></p>}
            {cur.access && cur.access.readable < cur.access.total && (
              <div className="note warning" role="status"><Icon n="lock" />
                <div className="grow"><p><b>{t("src.access", { n: formatCount(cur.access.readable, lang), m: formatCount(cur.access.total, lang) })}</b></p><p className="sm">{t("src.access.hint")}</p></div>
                <button className="btn" onClick={() => setGrant(cur.id)}>{t("src.access.grant")}</button>
              </div>
            )}
            {cur.warnings.map((w, i) => <p key={i} className="note warning"><Icon n="warning" /><span>{w}</span></p>)}
            <div style={{ marginTop: 14 }}><SourceTables source={cur} tables={tables} actions={actions(cur)} learning={learning} onLearn={(n) => void learn(n)} onHide={(k, v) => void toggleHidden(cur, k, v)} /></div>
          </div>
        )}
      </Frame>
      {grant && <GrantDialog source={grant} onClose={() => setGrant(null)} />}
      {rowsOf && <RowsDialog source={rowsOf.source} table={rowsOf.table} onClose={() => setRowsOf(null)} />}
      {buildOf && <BuildDialog source={buildOf.source} table={buildOf.table} onClose={() => setBuildOf(null)} />}
      {pw && <PasswordDialog project={project.path} source={pw} onClose={() => setPw(null)} />}
      {acc && <PasswordDialog project={project.path} source={acc} account onClose={() => setAcc(null)} />}
      {rm && (
        <Dialog title={t("sources.remove.title", { name: rm.name })} onClose={() => setRm(null)} footer={<><button className="btn" onClick={() => setRm(null)}>{t("common.cancel")}</button><button className="btn pri" onClick={() => void remove(rm)}>{t("sources.remove.do")}</button></>}>
          <p>{t("sources.remove.text")}</p>
        </Dialog>
      )}
      {diff && (
        <Dialog title={t("sources.diff.title")} onClose={() => { setDiff(null); toast(t("sources.diff.kept")); }} footer={<><button className="btn pri" onClick={() => { setDiff(null); toast(t("sources.diff.kept")); }}>{t("sources.diff.keep")}</button><button className="btn" onClick={() => void acceptReplace()}>{t("sources.diff.accept")}</button></>}>
          <ul>{diff.differences.map((d, i) => <li key={i} className="li"><Icon n="arr" /><span>{d}</span></li>)}</ul>
          <p className="mut sm mt">{t("sources.diff.note")}</p>
        </Dialog>
      )}
    </>
  );
}

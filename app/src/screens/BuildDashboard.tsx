import { useEffect, useState } from "react";
import { call, onEvent, toRpcError } from "../api/client";
import type { Agg, BuildOptions, RpcError } from "../api/types";
import { getLang, t } from "../i18n";
import { formatDate } from "../lib/format";
import { GRAINS, MAX_DIMS, MAX_MEASURES, ROWS, type BuildState, chosenMeasures, initialState, periodOk, toPlan } from "../lib/build";
import { go, handleError, putProject, waitJob } from "../store/actions";
import { set, useStore } from "../store/store";
import { Dialog, ErrorBox, Icon, Skeleton } from "../ui/kit";
import { PickPanel } from "../ui/TablePicker";

/** Служба предложила неизвестную функцию: окно показывает её как есть, а не падает. */
const aggLabel = (a: string): string => (["sum", "avg", "min", "max", "count"].includes(a) ? t(`build.agg.${a}` as never) : a);
const grainLabel = (g: string): string => (["day", "week", "month", "quarter", "year"].includes(g) ? t(`build.grain.${g}` as never) : g);

/** Окно сборки: этап изучения, потом предложение, которое уже отмечено, и «Собрать». */
export function BuildDialog({ source, table, onClose }: { source: string; table: string; onClose: () => void }) {
  const project = useStore((s) => s.project)!;
  const jobs = useStore((s) => s.jobs);
  const [opts, setOpts] = useState<BuildOptions | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [st, setSt] = useState<BuildState | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const dataUntil = project.sources.find((s) => s.id === source || (source === "local" && s.kind === "file"))?.dataUntil ?? null;

  useEffect(() => {
    let dead = false, mine: string | null = null;
    const got = new Map<string, BuildOptions>();
    setOpts(null); setErr(null); setSt(null);
    // события могут прийти раньше, чем вернётся номер задания: копим по номеру
    const off = onEvent((e) => { if (e.type === "build.options") { got.set(e.job, e.options); if (e.job === mine && !dead) setOpts(e.options); } });
    void (async () => {
      try {
        const r = await call("dashboard.options", { project: project.path, source, table });
        if (dead) return;
        mine = r.job; setJob(r.job);
        if (got.has(r.job)) setOpts(got.get(r.job)!);
        await waitJob(r.job);
        if (!dead && !got.has(r.job)) setErr({ code: "internal", message: t("build.fail") });
      } catch (e) { if (!dead) setErr(toRpcError(e)); }
    })();
    return () => { dead = true; off(); if (mine) void call("job.cancel", { job: mine }).catch(() => {}); };
  }, [project.path, source, table, attempt]);
  useEffect(() => { if (opts) setSt(initialState(opts, dataUntil)); }, [opts]); // eslint-disable-line react-hooks/exhaustive-deps

  const go_ = async () => {
    if (!opts || !st) return;
    setBusy(true);
    try {
      const r = await call("dashboard.build", { project: project.path, source, table, title: st.title.trim() || opts.title, plan: toPlan(st) });
      set((s) => ({ building: { ...s.building, [r.dashboard.id]: r.job } }));
      putProject(await call("project.get", { project: project.path }));
      onClose();
      go({ name: "dashboard", id: r.dashboard.id });
    } catch (e) { handleError(e); setBusy(false); }
  };

  const title = t("build.title", { name: table });
  if (err) return (
    <Dialog title={title} onClose={onClose} footer={<button className="btn" onClick={onClose}>{t("common.close")}</button>}>
      <ErrorBox error={err} onRetry={() => setAttempt((n) => n + 1)} />
    </Dialog>
  );
  if (!opts || !st) {
    const text = job ? jobs[job]?.text : "";
    return (
      <Dialog title={title} onClose={onClose} footer={<button className="btn" onClick={onClose}>{t("common.cancel")}</button>}>
        <p className="row" aria-live="polite"><Icon n="run" cls="spin" />{text || t("build.start")}</p>
        <div className="mt"><Skeleton lines={4} /></div>
      </Dialog>
    );
  }
  const nMeasures = chosenMeasures(st).length;
  const patch = (p: Partial<BuildState>) => setSt((s) => (s ? { ...s, ...p } : s));
  const setMeasure = (col: string, agg: Agg | null) => patch({ measures: { ...st.measures, [col]: agg } });
  const toggleDim = (col: string) => patch({ dims: st.dims.includes(col) ? st.dims.filter((x) => x !== col) : [...st.dims, col] });
  const dateInfo = opts.dates.find((d) => d.column === st.date);
  const ok = nMeasures > 0 && periodOk(st);
  const dimsFull = st.dims.length >= MAX_DIMS, measFull = nMeasures >= MAX_MEASURES;
  return (
    <Dialog title={title} onClose={onClose} cls="builddlg" footer={<>
      <span className="mut sm grow">{!nMeasures ? t("build.noMeasures") : t("build.tiles.note")}</span>
      <button className="btn" onClick={onClose}>{t("common.cancel")}</button>
      <button className="btn pri" disabled={!ok || busy} onClick={() => void go_()}>{busy ? t("build.working") : t("build.go")}</button></>}>
      {opts.warnings.length > 0 && (
        <div className="note warning" role="status" style={{ marginTop: 0 }}>
          <Icon n="warning" />
          <div className="grow"><p><b>{t("build.warnings")}</b></p><ul>{opts.warnings.map((w, i) => <li key={i} className="sm">{w}</li>)}</ul></div>
        </div>
      )}
      <div className="fld" style={{ marginTop: 10 }}>
        <label htmlFor="bd-title">{t("build.name")}</label>
        <input id="bd-title" className="inp" value={st.title} onChange={(e) => patch({ title: e.target.value })} />
      </div>
      <fieldset className="bd-set">
        <legend>{t("build.measures")} <span className="mut sm">{t("build.measures.hint", { n: MAX_MEASURES })}</span></legend>
        {opts.measures.map((m) => {
          const on = !!st.measures[m.column];
          const id = `bm-${m.column}`;
          return (
            <div key={m.column} className="bd-r">
              <input id={id} type="checkbox" checked={on} disabled={!on && measFull} title={!on && measFull ? t("build.limit", { n: MAX_MEASURES }) : undefined} onChange={(e) => setMeasure(m.column, e.target.checked ? (m.aggs.includes(m.agg) ? m.agg : m.aggs[0] ?? "sum") : null)} />
              <label htmlFor={id} className="grow"><span><b>{m.label}</b>{m.unit && !m.label.includes(m.unit) ? <span className="mut">, {m.unit}</span> : null}{m.suggested && <span className="chip not_checked bd-sug">{t("build.suggested")}</span>}</span>
                {m.note && <small className="mut">{m.note}</small>}</label>
              <select className="inp bd-sel" aria-label={t("build.agg.label", { name: m.label })} disabled={!on} value={st.measures[m.column] ?? m.agg} onChange={(e) => setMeasure(m.column, e.target.value as Agg)}>
                {[...new Set<string>([...m.aggs, st.measures[m.column] ?? m.agg])].map((a) => <option key={a} value={a}>{aggLabel(a)}</option>)}
              </select>
            </div>
          );
        })}
        <div className="bd-r">
          <input id="bm-rows" type="checkbox" checked={!!st.measures[ROWS]} disabled={!st.measures[ROWS] && measFull} onChange={(e) => setMeasure(ROWS, e.target.checked ? "count" : null)} />
          <label htmlFor="bm-rows" className="grow"><b>{t("build.rowsCount")}</b></label>
        </div>
      </fieldset>
      <fieldset className="bd-set">
        <legend>{t("build.period")}</legend>
        {opts.dates.length === 0 ? <p className="mut sm">{t("build.date.none")}</p> : (
          <>
            <div className="bd-g">
              <div className="fld"><label htmlFor="bd-date">{t("build.date")}</label>
                <select id="bd-date" className="inp" value={st.date ?? ""} onChange={(e) => patch({ date: e.target.value || null, grain: e.target.value ? st.grain ?? "month" : null })}>
                  {opts.dates.map((d) => <option key={d.column} value={d.column}>{d.label}</option>)}
                  <option value="">{t("build.date.off")}</option>
                </select></div>
              {st.date && <div className="fld"><label htmlFor="bd-grain">{t("build.grain")}</label>
                <select id="bd-grain" className="inp" value={st.grain ?? "month"} onChange={(e) => patch({ grain: e.target.value as BuildState["grain"] })}>
                  {[...new Set<string>([...GRAINS, st.grain ?? "month"])].map((g) => <option key={g} value={g}>{grainLabel(g)}</option>)}
                </select></div>}
            </div>
            {st.date && (
              <>
                <div className="bd-g">
                  <div className="fld"><label htmlFor="bd-from">{t("build.period.from")}</label><input id="bd-from" className="inp" type="date" value={st.start} aria-invalid={!periodOk(st) || undefined} onChange={(e) => patch({ start: e.target.value })} /></div>
                  <div className="fld"><label htmlFor="bd-to">{t("build.period.to")}</label><input id="bd-to" className="inp" type="date" value={st.last} aria-invalid={!periodOk(st) || undefined} onChange={(e) => patch({ last: e.target.value })} /></div>
                </div>
                {!periodOk(st) ? <p className="sm" style={{ color: "var(--bad)" }} role="alert">{t("build.period.bad")}</p>
                  : dateInfo && <p className="mut sm">{t("build.period.hint", { date: formatDate((dateInfo.until ?? dataUntil ?? "").slice(0, 10), getLang()) })}</p>}
              </>
            )}
          </>
        )}
      </fieldset>
      <fieldset className="bd-set">
        <legend>{t("build.dims")} <span className="mut sm">{t("build.dims.hint", { n: MAX_DIMS })}</span></legend>
        {opts.dims.length === 0 ? <p className="mut sm">{t("build.dims.none")}</p> : opts.dims.map((d) => {
          const on = st.dims.includes(d.column);
          return (
            <div key={d.column} className="bd-r">
              <input id={`bx-${d.column}`} type="checkbox" checked={on} disabled={!on && dimsFull} title={!on && dimsFull ? t("build.limit", { n: MAX_DIMS }) : undefined} onChange={() => toggleDim(d.column)} />
              <label htmlFor={`bx-${d.column}`} className="grow"><span><b>{d.label}</b>{d.distinct != null && <span className="mut">, {d.distinct}</span>}{d.suggested && <span className="chip not_checked bd-sug">{t("build.suggested")}</span>}</span></label>
            </div>
          );
        })}
      </fieldset>
    </Dialog>
  );
}

/** Вход «Собрать по таблице» с экрана дашбордов и начала: сначала выбор таблицы тем же списком, потом окно сборки. */
export function BuildFromTable({ onClose }: { onClose: () => void }) {
  const [pick, setPick] = useState<{ source: string; table: string } | null>(null);
  if (pick) return <BuildDialog source={pick.source} table={pick.table} onClose={onClose} />;
  return (
    <Dialog title={t("build.choose")} onClose={onClose} wide footer={<button className="btn" onClick={onClose}>{t("common.cancel")}</button>}>
      <p className="mut sm" style={{ marginBottom: 8 }}>{t("build.choose.text")}</p>
      <PickPanel mode="single" picked={[]} onPick={(c) => setPick({ source: c.source, table: c.name })} onClose={() => { /* выбор закрывает список: окно остаётся ради следующего шага */ }} />
    </Dialog>
  );
}

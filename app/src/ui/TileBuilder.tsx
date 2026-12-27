import { type ReactNode, useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { BuildOptions, ChartType, KindReason, RpcError, Tile, TileAgg, TilePick } from "../api/types";
import { t } from "../i18n";
import { GRAINS } from "../lib/build";
import { CHART_TYPES, switchType, typeAvailability } from "../lib/panelRules";
import { tableOptions } from "../lib/tableOptions";
import { KindGrid } from "./KindGrid";
import { ErrorBox, Icon, Skeleton } from "./kit";

export const MAX_TILE_MEASURES = 3, MAX_TILE_DIMS = 2;
const aggLabel = (a: string) => (a === "distinct" ? t("tb.agg.distinct") : t(`build.agg.${a}` as never));
export type Tab = "chart" | "look" | "sql" | "chat";

/** Первый выбор новой плитки: предложенный показатель по времени, если в таблице есть дата. */
export function firstPick(o: BuildOptions): TilePick {
  const m = o.measures.find((x) => x.suggested) ?? null;
  const date = o.dates[0]?.column ?? null;
  return { source: o.source, table: o.table, date, grain: date ? o.grain ?? "month" : null, measures: [m ? { column: m.column, agg: m.aggs.includes(m.agg) ? m.agg : m.aggs[0] ?? "sum" } : { column: null, agg: "count" }], dims: [] };
}

function useOptions(project: string, pick: TilePick | null | undefined) {
  const [o, setO] = useState<BuildOptions | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [n, setN] = useState(0);
  const source = pick?.source, table = pick?.table;
  useEffect(() => {
    if (!source || !table) return;
    let dead = false;
    setO(null); setErr(null);
    tableOptions(project, source, table).then((x) => { if (!dead) setO(x); }).catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [project, source, table, n]);
  return { o, err, retry: () => setN((x) => x + 1) };
}

/** Что считаем и как разбить. Каждое нажатие сразу уходит наружу. */
function PickForm({ project, pick, onPick, onTable }: { project: string; pick: TilePick; onPick: (p: TilePick) => void; onTable: () => void }) {
  const { o, err, retry } = useOptions(project, pick);
  const src = <button className="tb-src" onClick={onTable}><Icon n="db" /><span className="grow"><span className="mut sm">{t("tb.table")}</span><b title={pick.table}>{pick.table}</b></span><span className="lnk">{t("tb.change")}</span></button>;
  if (err) return <>{src}<ErrorBox error={err} onRetry={retry} /></>;
  if (!o) return <>{src}<p className="mut sm" aria-live="polite">{t("tb.learning")}</p><Skeleton lines={4} /></>;
  const label = (c: string) => o.measures.find((x) => x.column === c)?.label ?? o.dims.find((x) => x.column === c)?.label ?? o.moreDims?.find((x) => x.column === c)?.label ?? c;
  const aggsOf = (c: string | null): TileAgg[] => (c === null ? ["count"] : [...(o.measures.find((x) => x.column === c)?.aggs ?? []), ...(o.counts?.includes(c) ? (["distinct"] as const) : [])]);
  const columns = [...new Set([...o.measures.map((m) => m.column), ...(o.counts ?? [])])];
  const setM = (i: number, m: TilePick["measures"][number]) => onPick({ ...pick, measures: pick.measures.map((x, k) => (k === i ? m : x)) });
  const def = (c: string | null) => { const all = aggsOf(c), sug = o.measures.find((x) => x.column === c)?.agg; return { column: c, agg: (sug && all.includes(sug) ? sug : all[0] ?? "distinct") as TileAgg }; };
  const free = [null, ...columns].find((c) => !pick.measures.some((m) => m.column === c));
  const full = pick.dims.length >= MAX_TILE_DIMS;
  const toggle = (c: string) => onPick({ ...pick, dims: pick.dims.includes(c) ? pick.dims.filter((x) => x !== c) : [...pick.dims, c] });
  const chips = [...o.dims.map((d) => d.column), ...pick.dims.filter((d) => !o.dims.some((x) => x.column === d))];
  return (
    <>
      {src}
      <section><h4>{t("tb.measures")}</h4>
        {pick.measures.map((m, i) => (
          <div className="tb-m" key={i}>
            <select className="inp" aria-label={t("tb.measures")} value={m.column ?? ""} onChange={(e) => setM(i, def(e.target.value || null))}>
              <option value="">{t("tb.rowsCount")}</option>{[...new Set([...columns, ...(m.column ? [m.column] : [])])].map((c) => <option key={c} value={c}>{label(c)}</option>)}
            </select>
            {m.column && <select className="inp" aria-label={t("build.agg.label", { name: label(m.column) })} value={m.agg} onChange={(e) => setM(i, { ...m, agg: e.target.value as TileAgg })}>{[...new Set([...aggsOf(m.column), m.agg])].map((a) => <option key={a} value={a}>{aggLabel(a)}</option>)}</select>}
            {pick.measures.length > 1 && <button className="ib" aria-label={t("tb.rmMeasure")} onClick={() => onPick({ ...pick, measures: pick.measures.filter((_, k) => k !== i) })}><Icon n="x" /></button>}
          </div>
        ))}
        {pick.measures.length < MAX_TILE_MEASURES && free !== undefined && <button className="btn quiet sm" onClick={() => onPick({ ...pick, measures: [...pick.measures, def(free)] })}><Icon n="plus" />{t("tb.addMeasure")}</button>}
      </section>
      <section><h4>{t("tb.dims")}</h4>
        {o.dates.length > 0 && (
          <div className="tb-m">
            <select className="inp" aria-label={t("tb.time")} value={pick.grain ?? ""} onChange={(e) => onPick({ ...pick, date: pick.date ?? o.dates[0]!.column, grain: (e.target.value || null) as TilePick["grain"] })}>
              <option value="">{t("tb.time.none")}</option>{GRAINS.map((g) => <option key={g} value={g}>{t("tb.time")}: {t(`build.grain.${g}` as never)}</option>)}
            </select>
            {o.dates.length > 1 && <select className="inp" aria-label={t("build.date")} value={pick.date ?? ""} onChange={(e) => onPick({ ...pick, date: e.target.value })}>{o.dates.map((d) => <option key={d.column} value={d.column}>{d.label}</option>)}</select>}
          </div>)}
        <div className="well">{chips.map((c) => <button key={c} aria-pressed={pick.dims.includes(c)} disabled={full && !pick.dims.includes(c)} onClick={() => toggle(c)}>{label(c)}</button>)}</div>
        {!full && (o.moreDims ?? []).some((d) => !chips.includes(d.column)) && (
          <select className="inp tb-more" aria-label={t("tb.moreDims")} value="" onChange={(e) => e.target.value && toggle(e.target.value)}><option value="">{t("tb.moreDims")}</option>{o.moreDims!.filter((d) => !chips.includes(d.column)).map((d) => <option key={d.column} value={d.column}>{d.label}</option>)}</select>)}
      </section>
    </>
  );
}

function SqlTab({ project, tile, onSql, onOpen }: { project: string; tile: Tile; onSql: (sql: string) => void; onOpen: () => void }) {
  const [sql, setSql] = useState<{ text: string; analysis: string } | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState<RpcError | null>(null);
  useEffect(() => {
    let dead = false;
    call("analysis.get", { project, analysis: tile.analysisId }).then((a) => { if (dead) return; const q = a.steps.find((s) => s.id === tile.stepId)?.sql ?? ""; setSql({ text: q, analysis: a.title }); setText(q); }).catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [project, tile.analysisId, tile.stepId, tile.result?.ref]);
  if (err) return <ErrorBox error={err} />;
  if (!sql) return <Skeleton lines={5} />;
  const own = !!tile.pick || !!tile.ownSql;
  if (!own) return <><p className="mut sm">{t("tb.sql.shared", { title: sql.analysis })}</p><pre>{sql.text}</pre><button className="btn" onClick={onOpen}>{t("tb.sql.open")}</button></>;
  return (
    <>
      <p className="mut sm">{t(tile.pick ? "tb.sql.warn" : "tb.sql.own")}</p>
      <textarea className="inp tb-sql" aria-label={t("tb.tab.sql")} spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
      <button className="btn pri" disabled={!text.trim() || text === sql.text} onClick={() => onSql(text)}>{t("tb.sql.save")}</button>
    </>
  );
}

const SIZES = [["s", 4, 3], ["m", 6, 4], ["l", 8, 5], ["w", 12, 5]] as const;

/** Настройка плитки справа: «График», «Оформление», «Запрос». Плитка меняется на глазах, кнопки «Сохранить» нет. */
export function TileBuilder({ project, tile, pick, note, data, look, chat, onPick, onTable, onType, onSql, onPatch, onSize, onCopy, onRemove, onOpen, onClose }: {
  project: string; tile: Tile; pick: TilePick | null | undefined; note: string | null; data: ReactNode; look: ReactNode; /** разговор про эту плитку */ chat?: ReactNode;
  onPick: (p: TilePick) => void; onTable: () => void; onType: (k: ChartType) => void; onSql: (sql: string) => void; onPatch: (p: Partial<Tile>) => void; onSize: (w: number, h: number) => void; onCopy: () => void; onRemove: () => void; onOpen: () => void; onClose: () => void;
}) {
  const [tab, setTab] = useState<Tab>("chart");
  const [title, setTitle] = useState(tile.title);
  useEffect(() => { setTitle(tile.title); }, [tile.title]);
  const done = () => { const v = title.trim(); if (!v) setTitle(tile.title); else if (v !== tile.title) onPatch({ title: v }); };
  const cols = tile.result?.columns ?? [];
  const why = (k: ChartType): string | null => {
    if (tile.kinds) { const r: KindReason | null | undefined = tile.kinds[k]; return r ? t(`kind.${r}` as never) : null; }
    const a = typeAvailability(k, cols);
    return a.ok ? null : t(`ed.why.${a.why}` as never);
  };
  const tabs: Tab[] = ["chart", "look", "sql", ...(chat ? (["chat"] as const) : [])];
  return (
    <div className="tbd" role="form" aria-label={tile.title}>
      <div className="tb-h">
        <input className="tb-t" aria-label={t("tb.title")} maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} onBlur={done} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); setTitle(tile.title); } }} />
        <button className="ib" aria-label={t("tb.close")} title={t("tb.close")} onClick={onClose}><Icon n="x" /></button>
      </div>
      <div className="tb-tabs" role="tablist" onKeyDown={(e) => { const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0; if (!d) return; e.preventDefault(); const n = tabs[(tabs.indexOf(tab) + d + tabs.length) % tabs.length]!; setTab(n); (e.currentTarget.children[tabs.indexOf(n)] as HTMLElement).focus(); }}>
        {tabs.map((k) => <button key={k} role="tab" aria-selected={tab === k} tabIndex={tab === k ? 0 : -1} onClick={() => setTab(k)}>{t(`tb.tab.${k}` as never)}</button>)}
      </div>
      {tab === "chat" && <div className="cp tb-chat" role="tabpanel">{chat}</div>}
      <div className="tb-b" role="tabpanel" hidden={tab === "chat"}>
        {tab === "chart" && (<>
          {pick ? <PickForm project={project} pick={pick} onPick={onPick} onTable={onTable} /> : <p className="mut sm">{t(tile.ownSql ? "tb.sql.own" : "tb.fromStep")}</p>}
          {(pick || cols.length > 0) && <section><h4>{t("tb.kind")}</h4><KindGrid types={CHART_TYPES} value={tile.chart.type} why={why} onPick={onType} />{note && <p className="tb-note" role="status">{note}</p>}</section>}
          {data}
        </>)}
        {tab === "look" && (<>
          <section><h4>{t("tb.size")}</h4><div className="well">{SIZES.map(([k, w, h]) => <button key={k} aria-pressed={tile.at.w === w && tile.at.h === h} onClick={() => onSize(w, h)}>{t(`tb.size.${k}` as never)}</button>)}</div></section>
          <label className="chk1"><input type="checkbox" checked={!!tile.main} onChange={(e) => onPatch({ main: e.target.checked })} /><span>{t("tb.main")}<br /><span className="mut sm">{t("tb.main.hint")}</span></span></label>
          {look}
        </>)}
        {tab === "sql" && <SqlTab project={project} tile={tile} onSql={onSql} onOpen={onOpen} />}
      </div>
      <div className="tb-f"><button className="btn" onClick={onCopy}><Icon n="copy" />{t("tb.copy")}</button><span className="grow" /><button className="btn quiet dng" aria-label={t("dash.remove", { title: tile.title })} title={t("dash.remove", { title: tile.title })} onClick={onRemove}><Icon n="trash" /></button></div>
    </div>
  );
}

/** Смена вида у плитки, собранной не кнопками: столбцы берутся из результата. */
export const localType = (tile: Tile, k: ChartType) => switchType(tile.chart, k, tile.result?.columns ?? []);

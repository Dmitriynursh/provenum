// Выбор таблиц: список с поиском на службе, группами, избранным и правами. Общий для кнопки «Данные», подсказки по @ и окна «Собрать по таблице».
import { type MutableRefObject, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { RpcError, TableCard, TableRef } from "../api/types";
import { t, tp } from "../i18n";
import { latestOnly } from "../lib/lazy";
import { type PickRow, buildRows, canPick, favoriteHome, firstIndex, firstPickable, layout, nextIndex, refKey, schemaOf, shortName, windowRange } from "../lib/pick";
import { formatCount } from "../lib/format";
import { getLang } from "../i18n";
import { handleError, putProject } from "../store/actions";
import { getState, useStore } from "../store/store";
import { Dialog, ErrorBox, Icon } from "./kit";

/** Масштаб текста из настроек: высоты строк списка растут вместе с ним. */
const scale = (): number => (typeof document === "undefined" ? 1 : parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--k")) || 1);

/** Как источник называется в списке: у файлов «Файлы проекта». */
export function sourceLabel(source: string): string {
  if (source === "local") return t("pick.files");
  return getState().project?.sources.find((s) => s.id === source)?.name ?? source;
}

/** Данные списка: запрос на службе с задержкой ввода, устаревшие ответы отбрасываются. */
export function usePickData(query: string, enabled: boolean, locked: string | null) {
  const project = useStore((s) => s.project)!;
  const [cards, setCards] = useState<TableCard[] | null>(null);
  const [problems, setProblems] = useState<{ source: string; error: RpcError }[]>([]);
  const [error, setError] = useState<RpcError | null>(null);
  const [busy, setBusy] = useState(false);
  const seq = useRef(latestOnly());
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    const q = query.trim();
    const run = () => {
      const mine = seq.current.next();
      setBusy(true);
      call("table.list", { project: project.path, ...(q ? { search: q } : {}) })
        .then((r) => { if (!seq.current.isCurrent(mine)) return; setCards(r.tables); setProblems(r.problems); setError(null); setBusy(false); })
        .catch((e) => { if (!seq.current.isCurrent(mine)) return; setError(toRpcError(e)); setBusy(false); });
    };
    const id = setTimeout(run, q ? 250 : 0);
    return () => clearTimeout(id);
  }, [project.path, query, enabled, tick]);
  const rows = useMemo(() => buildRows(cards ?? [], project.sources, sourceLabel, locked), [cards, project.sources, locked]);
  // «Можно читать N из M» — из источников; нет сведений — по самому списку
  const access = useMemo(() => {
    const known = project.sources.map((s) => s.access).filter((a): a is { readable: number; total: number } => !!a);
    if (known.length) return { n: known.reduce((a, b) => a + b.readable, 0), m: known.reduce((a, b) => a + b.total, 0) };
    const sel = (cards ?? []).filter((c) => c.selected);
    return sel.length && !query.trim() ? { n: sel.filter((c) => c.access).length, m: sel.length } : null;
  }, [project.sources, cards, query]);
  return { rows, cards, busy, error, problems, access, reload: () => setTick((x) => x + 1), loaded: cards !== null };
}

/** Звезда: таблица или вся схема в избранное, хранится в источнике. */
export async function setFavorite(source: string, key: string, on: boolean): Promise<void> {
  const p = getState().project;
  if (!p) return;
  const home = favoriteHome(p.sources, source);
  const src = p.sources.find((s) => s.id === home);
  if (!home || !src) return;
  const cur = src.favorites ?? [];
  const next = on ? [...new Set([...cur, key])] : cur.filter((x) => x !== key);
  try {
    await call("source.update", { project: p.path, source: home, favorites: next });
    putProject(await call("project.get", { project: p.path }));
  } catch (e) { handleError(e); }
}

/** Что отправить администратору: готовый текст от службы и кнопка «Скопировать». */
export function GrantDialog({ source, schemas, onClose }: { source: string; schemas?: string[]; onClose: () => void }) {
  const project = useStore((s) => s.project)!;
  const [res, setRes] = useState<{ sql: string } | RpcError | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    let dead = false;
    call("source.grant", { project: project.path, source, ...(schemas?.length ? { schemas } : {}) }).then((r) => { if (!dead) setRes(r); }).catch((e) => { if (!dead) setRes(toRpcError(e)); });
    return () => { dead = true; };
  }, [project.path, source]); // eslint-disable-line react-hooks/exhaustive-deps
  const copy = async () => {
    if (!res || "code" in res) return;
    try { await navigator.clipboard.writeText(res.sql); } catch { /* буфер недоступен: текст виден и выделяется */ }
    setCopied(true); setTimeout(() => setCopied(false), 2500);
  };
  return (
    <Dialog title={t("grant.title")} onClose={onClose} wide footer={<>
      {res && !("code" in res) && <button className="btn pri" onClick={() => void copy()}><Icon n={copied ? "chk" : "copy"} />{copied ? t("grant.copied") : t("grant.copy")}</button>}
      <button className="btn" onClick={onClose}>{t("common.close")}</button></>}>
      <p className="mut sm">{t("grant.text")}</p>
      <div className="mt" aria-live="polite">
        {res === null ? <p className="mut sm">{t("grant.loading")}</p> : "code" in res ? <ErrorBox error={res} /> : <pre className="code" tabIndex={0} aria-label={t("grant.title")}>{res.sql}</pre>}
      </div>
    </Dialog>
  );
}

type Keys = MutableRefObject<((e: React.KeyboardEvent) => boolean) | null>;

/**
 * Панель выбора. mode: button — своё поле поиска; mention — запрос приходит из текста после @, клавиши ведёт поле ввода (keys);
 * single — одна таблица в окне, выбор сразу закрывает.
 */
export function PickPanel({ mode, query: qIn, picked, onPick, onClose, onClear, keys, listLabel, onActiveId, room }: {
  mode: "button" | "mention" | "single"; query?: string; picked: TableRef[]; onPick: (card: TableCard) => void; onClose: () => void; onClear?: () => void; keys?: Keys; listLabel?: string;
  /** сколько места есть под панелью: список ниже не растёт */ room?: number;
  /** какая строка сейчас под курсором: поле ввода называет её читателю экрана */ onActiveId?: (id: string | undefined) => void;
}) {
  const uid = useId();
  const [own, setOwn] = useState("");
  const query = mode === "mention" ? qIn ?? "" : own;
  const locked = mode === "single" ? null : picked[0]?.source ?? null;
  const d = usePickData(query, true, locked);
  const [active, setActive] = useState(-1);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(mode === "mention" ? 220 : 300); // высоту списка задаёт вёрстка (место под панелью), здесь она только измеряется
  const [grant, setGrant] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = list.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => { if (el.clientHeight) setViewH(el.clientHeight); });
    ro.observe(el);
    return () => ro.disconnect();
  });
  const k = scale();
  const rowH = Math.round(50 * k), headH = Math.round(32 * k);
  const lay = useMemo(() => layout(d.rows, rowH, headH), [d.rows, rowH, headH]);
  const range = windowRange(lay.tops, lay.total, scrollTop, viewH);
  // после нового ответа курсор на первой таблице; по умолчанию ничего не выбрано, пока человек не нажал стрелку (в @ — сразу первая)
  useEffect(() => { setActive(mode === "button" ? -1 : firstPickable(d.rows)); }, [d.rows, mode]);
  useEffect(() => {
    const el = list.current;
    if (!el || active < 0) return;
    const top = lay.tops[active] ?? 0, h = d.rows[active]?.kind === "head" ? headH : rowH;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + h > el.scrollTop + el.clientHeight) el.scrollTop = top + h - el.clientHeight;
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps
  const pickAt = (i: number) => { const r = d.rows[i]; if (r?.kind === "table" && canPick(r)) { onPick(r.card); if (mode === "single") onClose(); } };
  const onKey = useCallback((e: React.KeyboardEvent): boolean => {
    if (e.nativeEvent.isComposing) return false;
    const act = active < 0 ? firstIndex(d.rows) - 1 : active;
    if (e.key === "ArrowDown") { setActive(nextIndex(d.rows, active < 0 ? -1 : act, 1)); return true; }
    if (e.key === "ArrowUp") { setActive(active <= 0 ? active : nextIndex(d.rows, act, -1)); return true; }
    if (e.key === "Enter" || (e.key === "Tab" && mode === "mention" && !e.shiftKey)) { if (active >= 0) { pickAt(active); return true; } return e.key === "Enter" && mode !== "button" ? true : false; }
    if (e.key === "Escape" && mode !== "single") { onClose(); return true; }
    return false;
  }, [active, d.rows, mode]); // eslint-disable-line react-hooks/exhaustive-deps
  if (keys) keys.current = onKey;
  const pickedKeys = useMemo(() => new Set(picked.map(refKey)), [picked]);
  const sources = useStore((s) => s.project?.sources ?? []);
  const lockedName = locked ? sourceLabel(locked) : "";
  const closedSource = useMemo(() => {
    const c = (d.cards ?? []).find((x) => x.selected && !x.access);
    return c?.source ?? sources.find((s) => s.access && s.access.readable < s.access.total)?.id ?? null;
  }, [d.cards, sources]);
  const optId = (i: number) => `${uid}-o${i}`;
  useEffect(() => { onActiveId?.(active >= 0 && d.rows[active]?.kind === "table" ? optId(active) : undefined); }, [active, d.rows]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onActiveId?.(undefined), []); // eslint-disable-line react-hooks/exhaustive-deps
  const empty = d.loaded && d.rows.length === 0;
  return (
    <>
      <div className={`pk ${mode}`} style={room ? ({ "--pkroom": `${room}px` } as React.CSSProperties) : undefined} onMouseDown={(e) => { if (mode !== "mention" && (e.target as HTMLElement).tagName !== "INPUT") e.preventDefault(); }}>
        {mode !== "mention" && (
          <div className="pk-s">
            <Icon n="find" />
            <input autoFocus className="pk-in" role="combobox" aria-expanded="true" aria-controls={`${uid}-l`} aria-autocomplete="list" aria-activedescendant={active >= 0 ? optId(active) : undefined}
              aria-label={t("pick.search")} placeholder={t("pick.search")} value={own} autoComplete="off" spellCheck={false}
              onChange={(e) => setOwn(e.target.value)}
              onKeyDown={(e) => { if (onKey(e)) { e.preventDefault(); e.stopPropagation(); } }} />
            {own && <button className="ib" style={{ width: 24, height: 24 }} aria-label={t("pick.search.clear")} onClick={() => setOwn("")}><Icon n="x" /></button>}
          </div>
        )}
        {mode === "mention" && <div className="pk-at"><Icon n="find" /><span>@{qIn}</span><span className="mut sm grow" style={{ textAlign: "end" }}>{t("pick.keys")}</span></div>}
        {mode !== "single" && new Set(sources.map((x) => (x.kind === "file" ? "local" : x.id))).size > 1 && (locked ? <p className="pk-n"><Icon n="info" /><span>{t("pick.mixed", { name: lockedName })}</span></p> : mode !== "mention" && <p className="pk-n mut"><Icon n="info" /><span>{t("pick.mixed.hint")}</span></p>)}
        {d.access && d.access.n < d.access.m && (
          <p className="pk-n warn" role="status"><Icon n="lock" />
            <span className="grow"><b>{t("pick.access", { n: formatCount(d.access.n, getLang()), m: formatCount(d.access.m, getLang()) })}.</b> {t("pick.access.rest")}</span>
            {closedSource && <button className="lnk" onClick={() => setGrant(closedSource)}>{t("pick.grant")}</button>}
          </p>
        )}
        {d.problems.map((p) => <p key={p.source} className="pk-n warn" role="status"><Icon n="warning" /><span>{t("pick.problem", { name: sourceLabel(p.source) })}</span></p>)}
        <div className="pk-box">
          {d.error ? <div style={{ padding: 10 }}><ErrorBox error={d.error} onRetry={d.reload} /></div>
            : !d.loaded ? <p className="mut sm" style={{ padding: 14 }} aria-live="polite">{t("pick.loading")}</p>
            : empty ? <p className="mut sm" style={{ padding: 14 }} aria-live="polite">{query.trim() ? t("pick.none") : t("pick.empty")}</p>
            : (
              <div className="pk-list" id={`${uid}-l`} role="listbox" aria-multiselectable={mode !== "single"} aria-label={listLabel ?? t("pick.list")} ref={list} onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}>
                <div style={{ height: lay.total, position: "relative" }}>
                  {d.rows.slice(range.from, range.to).map((r, j) => {
                    const i = range.from + j;
                    if (r.kind === "head") return <HeadRow key={r.key} row={r} top={lay.tops[i]!} h={headH} />;
                    return <TableRow key={r.key} id={optId(i)} row={r} top={lay.tops[i]!} h={rowH} on={pickedKeys.has(refKey({ source: r.card.source, name: r.card.name }))} act={i === active} onPick={() => { setActive(i); pickAt(i); }} multi={mode !== "single"} />;
                  })}
                </div>
              </div>
            )}
          {d.busy && d.loaded && <span className="pk-busy mut sm" aria-live="polite"><Icon n="run" cls="spin" />{t("pick.loading")}</span>}
        </div>
        {mode === "button" && (
          <div className="pk-f">
            <span className="mut sm grow" aria-live="polite">{picked.length ? tp("pick.selected", picked.length) : ""}</span>
            {picked.length > 0 && onClear && <button className="btn quiet" onClick={onClear}>{t("pick.clear")}</button>}
            <button className="btn pri" onClick={onClose}>{t("pick.done")}</button>
          </div>
        )}
      </div>
      {grant && <GrantDialog source={grant} onClose={() => setGrant(null)} />}
    </>
  );
}

function HeadRow({ row, top, h }: { row: Extract<PickRow, { kind: "head" }>; top: number; h: number }) {
  const title = row.title || t("pick.fav");
  return (
    <div role="presentation" className={`pk-h ${row.other ? "dim" : ""}`} style={{ top, height: h }}>
      {!row.title && <Icon n="star" cls="fav" />}
      <b>{title}</b><span className="mut sm">{row.count}</span>
      <span className="grow" />
      {row.schemaKey && (
        <button tabIndex={-1} className={`pk-star ${row.fav ? "on" : ""}`} aria-pressed={row.fav} aria-label={row.fav ? t("pick.fav.schema.remove", { name: row.title }) : t("pick.fav.schema.add", { name: row.title })} title={row.fav ? t("pick.fav.schema.remove", { name: row.title }) : t("pick.fav.schema.add", { name: row.title })}
          onClick={(e) => { e.stopPropagation(); void setFavorite(row.source, row.schemaKey!, !row.fav); }}><Icon n="star" /></button>
      )}
    </div>
  );
}

function TableRow({ id, row, top, h, on, act, onPick, multi }: { id: string; row: Extract<PickRow, { kind: "table" }>; top: number; h: number; on: boolean; act: boolean; onPick: () => void; multi: boolean }) {
  const c = row.card;
  const dis = row.closed || row.other;
  const sch = schemaOf(c.name);
  const showSchema = sch !== "" && c.source !== "local";
  const note = row.closed ? t("pick.noAccess") : row.other ? t("pick.otherSource") : "";
  const meta = [c.comment, c.rows != null ? tp("common.rows", c.rows) : "", c.match?.length ? t("pick.match", { cols: c.match.join(", ") }) : ""].filter(Boolean).join(" · ");
  return (
    <div id={id} role="option" aria-selected={on} aria-disabled={dis || undefined} aria-label={`${c.name}${note ? `. ${note}` : ""}${meta ? `. ${meta}` : ""}`}
      className={`pk-o ${on ? "on" : ""} ${act ? "act" : ""} ${dis ? "dis" : ""}`} style={{ top, height: h }} onClick={onPick} title={row.closed ? t("pick.noAccess.row") : row.other ? t("pick.otherSource.row") : undefined}>
      <span className={`pk-ck ${multi ? "" : "r"}`} aria-hidden="true">{row.closed ? <Icon n="lock" /> : on ? <Icon n="chk" /> : null}</span>
      <span className="pk-t" aria-hidden="true">
        <span className="pk-n1">{showSchema && <span className="mut">{sch}.</span>}<b>{showSchema ? shortName(c.name) : c.name}</b></span>
        {meta && <small className="mut">{meta}</small>}
      </span>
      {note && <span className="pk-no" aria-hidden="true">{note}</span>}
      <button tabIndex={-1} className={`pk-star ${row.fav ? "on" : ""}`} aria-pressed={row.fav} aria-label={row.fav ? t("pick.fav.remove", { name: c.name }) : t("pick.fav.add", { name: c.name })} title={row.fav ? t("pick.fav.remove", { name: c.name }) : t("pick.fav.add", { name: c.name })}
        onClick={(e) => { e.stopPropagation(); void setFavorite(c.source, c.name, !row.fav); }}><Icon n="star" /></button>
    </div>
  );
}

/** Плашки выбранных таблиц над полем: крестиком снимаются. Пусто — «Весь источник». */
export function TableChips({ tables, onRemove, readOnly }: { tables: TableRef[]; onRemove?: (r: TableRef) => void; readOnly?: boolean }) {
  if (tables.length === 0) return <p className="pk-chips"><span className="pk-all" title={t("pick.all.title")}><Icon n="db" />{t("pick.all")}</span></p>;
  return (
    <ul className="pk-chips" aria-label={t("pick.chips")}>
      {tables.map((r) => (
        <li key={refKey(r)} className="pk-chip" title={r.name}>
          <Icon n="db" /><span>{r.name}</span>
          {!readOnly && onRemove && <button aria-label={t("pick.remove", { name: r.name })} onClick={() => onRemove(r)}><Icon n="x" /></button>}
        </li>
      ))}
    </ul>
  );
}


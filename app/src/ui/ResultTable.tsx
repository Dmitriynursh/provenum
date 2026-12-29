import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { resultPage } from "../api/pages";
import { toRpcError } from "../api/client";
import type { Cell, ResultInfo, RpcError } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatCell, formatDateValue, formatDecimalString, tidyCell, isNumericType, sumDecimals } from "../lib/format";
import { PAGE_SIZE, ROW_H, contentHeight, pagesFor, toTsv, visibleRange } from "../lib/table";
import { openPassport, toast } from "../store/actions";
import { fmtValue, Dot, ErrorBox, Icon } from "./kit";

/** Копирование таблицы из меню «…» шага: каждая открытая таблица записывает сюда свою функцию. */
export const copyTable = new Map<string, () => void>();

export function ResultTable({ result, project, onRerun, height = 420, state, label = (n) => n }: { label?: (name: string) => string; result: ResultInfo; project: string; onRerun?: () => void; height?: number; state?: "clean" | "warning" | "blocked" | "not_checked" | "accepted" | "stale" }) {
  const lang = getLang();
  const [sort, setSort] = useState<{ column: string; desc: boolean } | null>(null);
  const [filter, setFilter] = useState("");
  const [applied, setApplied] = useState("");
  const [total, setTotal] = useState(result.rows);
  const [, bump] = useState(0);
  const [err, setErr] = useState<RpcError | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [sel, setSel] = useState<{ a: number; b: number } | null>(null);
  const [pin, setPin] = useState(true);
  const pages = useRef(new Map<number, { rows: Cell[][]; index: number[] }>());
  const loading = useRef(new Set<number>());
  const gen = useRef(0);
  const vp = useRef<HTMLDivElement>(null);
  const cols = result.columns;
  const grid = useMemo(() => ({ gridTemplateColumns: `repeat(${cols.length}, minmax(120px, 1fr))`, minWidth: cols.length * 120 }), [cols.length]);

  // новый результат, сортировка или отбор — страницы заново
  useEffect(() => {
    gen.current++;
    pages.current.clear();
    loading.current.clear();
    setTotal(result.rows);
    setErr(null);
    setSel(null);
    setScrollTop(0);
    if (vp.current) vp.current.scrollTop = 0;
    bump((x) => x + 1);
  }, [result.ref, sort?.column, sort?.desc, applied]);

  useEffect(() => {
    const id = setTimeout(() => setApplied(filter.trim()), 350);
    return () => clearTimeout(id);
  }, [filter]);

  const viewH = height - 32 - 40;
  const { first, last, shift } = visibleRange(scrollTop, viewH, total);

  const fetchPage = useCallback((p: number) => {
    if (pages.current.has(p) || loading.current.has(p)) return;
    loading.current.add(p);
    const g = gen.current;
    resultPage({ project, ref: result.ref, offset: p * PAGE_SIZE, limit: PAGE_SIZE, sort: sort ?? undefined, filter: applied || undefined })
      .then((r) => {
        if (g !== gen.current) return;
        pages.current.set(p, { rows: r.rows, index: r.index });
        setTotal(r.total);
        bump((x) => x + 1);
      })
      .catch((e) => { if (g === gen.current) setErr(toRpcError(e)); })
      .finally(() => loading.current.delete(p));
  }, [project, result.ref, sort, applied]);

  useEffect(() => {
    const need = pagesFor(first, last);
    need.forEach(fetchPage);
    // кэш не растёт без предела: держим окно вокруг видимого
    if (pages.current.size > 40) {
      const keep = new Set(need);
      for (const k of pages.current.keys()) if (!keep.has(k) && pages.current.size > 30) pages.current.delete(k);
    }
  }, [first, last, fetchPage, total]);

  // шаг дат только из dateStep колонки; нет поля — полная дата. При копировании всегда исходное (ISO) значение
  const cellText = (v: Cell, k: number) => ((cols[k]!.type === "date" || cols[k]!.type === "datetime") && typeof v === "string" ? formatDateValue(v, cols[k]!.type, cols[k]!.dateStep, lang) : tidyCell(v, cols[k]!.type, lang));
  const copyText = (v: Cell, k: number) => ((cols[k]!.type === "date" || cols[k]!.type === "datetime") && v != null ? String(v) : formatCell(v, cols[k]!.type, lang));
  const rowAt = (i: number): Cell[] | undefined => pages.current.get(Math.floor(i / PAGE_SIZE))?.rows[i % PAGE_SIZE];
  const sourceRow = (i: number): number => pages.current.get(Math.floor(i / PAGE_SIZE))?.index[i % PAGE_SIZE] ?? i;

  const selRows = (): number[] => {
    if (!sel) return [];
    const a = Math.min(sel.a, sel.b), b = Math.max(sel.a, sel.b);
    return Array.from({ length: Math.min(b - a + 1, 5000) }, (_, k) => a + k);
  };
  const copy = () => {
    const idx = sel ? selRows() : Array.from({ length: Math.max(0, last - first) }, (_, k) => first + k);
    const rows = idx.map((i) => rowAt(i)).filter((r): r is Cell[] => !!r).map((r) => r.map((c, k) => copyText(c, k)));
    void navigator.clipboard?.writeText(toTsv(cols.map((c) => c.name), rows));
    toast(t("table.copied", { n: rows.length }));
  };
  useEffect(() => { copyTable.set(result.ref, copy); return () => { copyTable.delete(result.ref); }; });
  const compactBar = total < 15 && !applied && !filter && !sel; // маленькой таблице панель отбора не нужна; копирование в меню «…» шага
  // итоги по выделению: точная сумма десятичных строк по загруженным строкам
  const sums = (() => {
    if (!sel) return [] as { name: string; value: string }[];
    const idx = selRows();
    const loaded = idx.map((i) => rowAt(i)).filter((r): r is Cell[] => !!r);
    return cols.map((c, k) => ({ c, k })).filter(({ c }) => isNumericType(c.type)).slice(0, 3)
      .map(({ c, k }) => ({ name: c.name, value: formatDecimalString(sumDecimals(loaded.map((r) => (r[k] as string | number | null) ?? null)), lang) }));
  })();
  const partial = !!sel && selRows().some((i) => !rowAt(i));
  const sortBy = (name: string) => setSort((s) => (!s || s.column !== name ? { column: name, desc: false } : !s.desc ? { column: name, desc: true } : null));

  if (err) return <ErrorBox error={err} onRetry={onRerun} retryLabel={t("step.run")} />;
  const rowsOut: React.ReactNode[] = [];
  for (let i = first; i < last; i++) {
    const row = rowAt(i);
    const selected = !!sel && i >= Math.min(sel.a, sel.b) && i <= Math.max(sel.a, sel.b);
    rowsOut.push(
      <div key={i} className="tr" role="row" aria-rowindex={i + 2} aria-selected={selected} style={{ ...grid, height: ROW_H }}
        onClick={(e) => setSel(e.shiftKey && sel ? { a: sel.a, b: i } : { a: i, b: i })}>
        {cols.map((c, k) => {
          if (!row) return <span key={k} className="ph0" role="cell"><i /></span>;
          const v = row[k] ?? null;
          const num = isNumericType(c.type);
          const text = cellText(v, k);
          return (
            <span key={k} role="cell" className={num ? "r num" : ""} title={num && v != null ? fmtValue(v, c.unit).full : text}>
              {num && v != null ? (
                <button className={`n ${state ?? "clean"}`} style={{ fontWeight: 500 }} title={text === formatCell(v, c.type, lang) ? t("passport.open") : `${fmtValue(v, c.unit).full} · ${t("passport.open")}`}
                  onClick={(e) => { e.stopPropagation(); openPassport({ ref: result.ref, column: c.name, row: sourceRow(i) }); }}>{text}<Dot state={state ?? "clean"} /></button>
              ) : text}
            </span>
          );
        })}
      </div>,
    );
  }
  return (
    <div className={`rt ${pin ? "pin" : ""}`}>
      {!compactBar && <div className="tb">
        <input className="inp" style={{ maxWidth: 240, minHeight: 28 }} type="search" placeholder={t("table.filter")} aria-label={t("table.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} />
        <span className="mut num" aria-live="polite">{applied ? t("table.filtered", { n: total, total: result.rows }) : tp("common.rows", total)}{result.truncated ? ` · ${t("table.truncated")}` : ""}</span>
        <span className="grow" />
        <label className="row sm mut" style={{ gap: 4 }}><input type="checkbox" checked={pin} onChange={(e) => setPin(e.target.checked)} />{t("table.pin")}</label>
        {sel && <span className="mut num" aria-live="polite">{tp("table.selected", selRows().length)}{sums.length > 0 && <> · {t("table.sum")}: {sums.map((x) => `${x.name} ${x.value}`).join("; ")}</>}{partial ? ` (${t("table.sum.partial")})` : ""}</span>}
        <button className="btn" style={{ minHeight: 28 }} onClick={copy}><Icon n="copy" />{sel ? t("table.copySel") : t("table.copy")}</button>
      </div>}
      {applied && (
        <div className="filtnote" role="note"><Icon n="warning" /><span className="grow">{t("table.filterNote")}</span><button className="lnk" onClick={() => { setFilter(""); setApplied(""); }}>{t("table.filterReset")}</button></div>
      )}
      <div ref={vp} className="vp" style={{ maxHeight: height }} tabIndex={0} role="table" aria-label={t("table.label")} aria-rowcount={total + 1}
        onScroll={(e) => setScrollTop((e.target as HTMLDivElement).scrollTop)}
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.code === "KeyC") { e.preventDefault(); copy(); return; }
          // выбор строк с клавиатуры: стрелки двигают, Shift расширяет, Escape снимает
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            const d = e.key === "ArrowDown" ? 1 : -1;
            const head = sel ? sel.b : -1 + (d > 0 ? 0 : total + 1);
            const to = Math.max(0, Math.min(total - 1, head + d));
            setSel(e.shiftKey && sel ? { a: sel.a, b: to } : { a: to, b: to });
            const v = vp.current;
            if (v) { const y = to * ROW_H; if (total * ROW_H <= 10_000_000) { if (y < v.scrollTop) v.scrollTop = y; else if (y + ROW_H > v.scrollTop + viewH) v.scrollTop = y + ROW_H - viewH; } }
          } else if (e.key === "Escape" && sel) { setSel(null); e.stopPropagation(); }
        }}>
        <div className="hd" role="row" aria-rowindex={1} style={grid}>
          {cols.map((c) => (
            <button key={c.name} role="columnheader" className={isNumericType(c.type) ? "r" : ""} aria-sort={sort?.column === c.name ? (sort.desc ? "descending" : "ascending") : "none"} onClick={() => sortBy(c.name)} title={t("table.sort")}>
              {c.hidden && <span title={t("table.hidden")} aria-label={t("table.hidden")} role="img" style={{ display: "inline-flex" }}><Icon n="eyeoff" /></span>}<span style={{ overflow: "hidden", textOverflow: "ellipsis" }} title={label(c.name) === c.name ? undefined : c.name}>{label(c.name)}{c.unit && c.unit !== "%" ? `, ${c.unit}` : c.unit === "%" ? ", %" : ""}</span>
              {sort?.column === c.name && <Icon n={sort.desc ? "sortd" : "sorta"} />}
            </button>
          ))}
        </div>
        {total === 0 ? (
          <p className="mut" style={{ padding: 16 }}>{applied ? t("table.noMatch") : t("table.empty")}</p>
        ) : (
          <div style={{ height: contentHeight(total) }}>
            <div className="rows" style={{ height: Math.min(viewH, total * ROW_H), overflow: "hidden", minWidth: grid.minWidth }}>
              <div style={{ transform: `translateY(${-shift}px)` }}>{rowsOut}</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

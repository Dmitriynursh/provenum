import { useEffect, useRef, useState } from "react";
import { call } from "../api/client";
import type { Cell, DashFilter, FilterColumn, FilterTarget, FilterValues } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatCount } from "../lib/format";
import { handleError } from "../store/actions";
import { Dialog, Icon, Skeleton } from "./kit";

const cellText = (v: Cell): string => (v == null || v === "" ? t("ed.filter.empty") : String(v));
const sameCell = (a: Cell, b: Cell) => a === b;

/** Список значений колонки с поиском и числом строк: несколько значений на выбор. */
export function FilterValuesMenu({ project, filter, onChange, onClose }: { project: string; filter: DashFilter; onChange: (values: Cell[]) => void; onClose: () => void }) {
  const [search, setSearch] = useState("");
  const [data, setData] = useState<FilterValues | null>(null);
  const target: FilterTarget = filter.targets[0]!;
  const box = useRef<HTMLDivElement>(null);
  const q = useRef<HTMLInputElement>(null);
  useEffect(() => {
    let dead = false;
    const id = setTimeout(() => { call("filter.values", { project, target, ...(search.trim() ? { search: search.trim() } : {}) }).then((r) => { if (!dead) setData(r); }).catch(handleError); }, search ? 180 : 0);
    return () => { dead = true; clearTimeout(id); };
  }, [project, search, target.column, target.table, target.source]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { q.current?.focus(); }, []);
  useEffect(() => {
    const off = (e: MouseEvent) => { if (!box.current?.parentElement?.contains(e.target as Node)) onClose(); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [onClose]);
  const on = (v: Cell) => filter.values.some((x) => sameCell(x, v));
  const toggle = (v: Cell) => onChange(on(v) ? filter.values.filter((x) => !sameCell(x, v)) : [...filter.values, v]);
  return (
    <div className="menu fvm" ref={box} role="dialog" aria-label={t("ed.filter.values", { name: filter.label })} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <input ref={q} className="inp" type="search" placeholder={t("ed.filter.search")} aria-label={t("ed.filter.search")} value={search} onChange={(e) => setSearch(e.target.value)} />
      <div className="fv-list" role="group" aria-label={filter.label}>
        {!data ? <Skeleton lines={3} /> : data.values.length === 0 ? <p className="mut sm">{t("ed.filter.none")}</p> : data.values.map((v) => (
          <label key={String(v.value)} className="chk1 fv-row"><input type="checkbox" checked={on(v.value)} onChange={() => toggle(v.value)} /><span className="grow">{cellText(v.value)}</span><span className="mut sm num">{formatCount(v.count, getLang())}</span></label>
        ))}
        {data?.more && <p className="mut sm">{t("ed.filter.more")}</p>}
      </div>
      <div className="row fv-foot">
        <span className="mut sm grow">{filter.values.length === 0 ? t("ed.filter.inactive") : tp("ed.filter.picked", filter.values.length)}</span>
        <button className="btn sm" disabled={filter.values.length === 0} onClick={() => onChange([])}>{t("ed.filter.clear")}</button>
        <button className="btn sm pri" onClick={onClose}>{t("ed.done")}</button>
      </div>
    </div>
  );
}

/** Выбрать колонку для нового фильтра: поиск по названию, видно, на сколько плиток подействует. */
export function AddFilterDialog({ project, dashboard, existing, onAdd, onClose }: { project: string; dashboard: string; existing: DashFilter[]; onAdd: (c: FilterColumn) => void; onClose: () => void }) {
  const [cols, setCols] = useState<FilterColumn[] | null>(null);
  const [q, setQ] = useState("");
  useEffect(() => { void call("filter.columns", { project, dashboard }).then((r) => setCols(r.columns)).catch(handleError); }, [project, dashboard]);
  const list = (cols ?? []).filter((c) => !q.trim() || c.label.toLowerCase().includes(q.trim().toLowerCase()) || c.targets.some((x) => x.column.toLowerCase().includes(q.trim().toLowerCase())));
  const used = (c: FilterColumn) => existing.some((f) => f.targets.some((x) => c.targets.some((y) => y.table === x.table && y.column === x.column)));
  return (
    <Dialog title={t("ed.filter.add")} onClose={onClose} footer={<button className="btn" onClick={onClose}>{t("common.cancel")}</button>}>
      <input className="inp" type="search" autoFocus placeholder={t("ed.filter.findCol")} aria-label={t("ed.filter.findCol")} value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="list" style={{ maxHeight: 320, overflow: "auto", marginTop: 8 }}>
        {!cols ? <Skeleton lines={3} /> : list.length === 0 ? <p className="mut sm">{t("ed.filter.noCols")}</p> : list.map((c) => (
          <button key={c.label + c.targets[0]!.column} className="li" disabled={used(c)} onClick={() => onAdd(c)}>
            <Icon n="filt" /><span className="grow"><b>{c.label}</b><br /><span className="mut sm">{c.targets.map((x) => `${x.table}.${x.column}`).join(", ")}{c.distinct != null ? ` · ${tp("ed.filter.distinct", c.distinct)}` : ""} · {tp("ed.filter.tiles", c.tiles.length)}</span></span>
            {used(c) && <span className="mut sm">{t("ed.filter.used")}</span>}
          </button>
        ))}
      </div>
      <p className="mut sm mt">{t("ed.filter.explain")}</p>
    </Dialog>
  );
}

/** Строка фильтров вверху дашборда: «Филиал: Алматы, Астана ×» и «+ Фильтр». */
export function FilterBar({ project, dashboard, filters, onChange, canEdit = true, editing = false, variant = "row", autoOpen = null, onAdded }: { project: string; dashboard: string; filters: DashFilter[]; onChange: (fn: (cur: DashFilter[]) => DashFilter[]) => void; canEdit?: boolean; editing?: boolean; variant?: "row" | "button"; autoOpen?: string | null; onAdded?: (id: string) => void }) {
  const [add, setAdd] = useState(false);
  const [open, setOpen] = useState<string | null>(autoOpen);
  useEffect(() => { if (autoOpen) setOpen(autoOpen); }, [autoOpen]);
  const summary = (f: DashFilter) => (f.values.length === 0 ? t("ed.filter.noValues") : f.values.length <= 2 ? f.values.map(cellText).join(", ") : `${f.values.slice(0, 2).map(cellText).join(", ")} +${f.values.length - 2}`);
  // без фильтров при просмотре строки нет: одна небольшая кнопка «Фильтр» в шапке; строка с пояснением — в режиме правки
  if (variant === "button" ? filters.length > 0 || editing || !canEdit : filters.length === 0 && !editing) return null;
  if (variant === "button") {
    return (
      <>
        <button className="btn sm quiet" onClick={() => setAdd(true)}><Icon n="filt" />{t("ed.filter.addShort")}</button>
        {add && <AddFilterDialog project={project} dashboard={dashboard} existing={filters} onClose={() => setAdd(false)} onAdd={(c) => { const id = `f${Date.now()}`; onChange((cur) => [...cur, { id, label: c.label, targets: c.targets, values: [] }]); onAdded?.(id); setAdd(false); }} />}
      </>
    );
  }
  return (
    <div className="fbar" role="group" aria-label={t("ed.filter.title")}>
      {filters.map((f) => (
        <span key={f.id} className="mw fchip-w">
          <span className={`fchip ${f.values.length === 0 ? "off" : ""}`}>
            <button className="fb" aria-haspopup="dialog" aria-expanded={open === f.id} onClick={() => setOpen(open === f.id ? null : f.id)} title={f.values.map(cellText).join(", ")}><b>{f.label}</b>: {summary(f)}</button>
            <button className="fx" aria-label={t("ed.filter.remove", { name: f.label })} title={t("ed.filter.remove", { name: f.label })} onClick={() => onChange((cur) => cur.filter((x) => x.id !== f.id))}><Icon n="x" /></button>
          </span>
          {open === f.id && <FilterValuesMenu project={project} filter={f} onChange={(values) => onChange((cur) => cur.map((x) => (x.id === f.id ? { ...x, values } : x)))} onClose={() => setOpen(null)} />}
        </span>
      ))}
      {canEdit && <button className="btn sm quiet" onClick={() => setAdd(true)}><Icon n="plus" />{t("ed.filter.addShort")}</button>}
      {editing && <span className="mut sm">{t("ed.filter.hint")}</span>}
      {add && <AddFilterDialog project={project} dashboard={dashboard} existing={filters} onClose={() => setAdd(false)} onAdd={(c) => {
        const id = `f${Date.now()}`;
        onChange((cur) => [...cur, { id, label: c.label, targets: c.targets, values: [] }]);
        setAdd(false); setOpen(id);
      }} />}
    </div>
  );
}

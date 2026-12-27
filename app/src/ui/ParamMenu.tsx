import { useEffect, useRef, useState } from "react";
import { call } from "../api/client";
import type { Param, ParamValue, Preset } from "../api/types";
import { getLang, paramLabel, t } from "../i18n";
import { formatDate } from "../lib/format";
import { endToLast, isRange, lastToEnd, periodBeyondData } from "../lib/params";
import { periodInvalid, periodProblem } from "../store/edits";
import { Dot, Icon } from "./kit";

/** Быстрые периоды считает служба по поясу проекта; пока ответа нет, список пуст. */
function usePresets(project: string | undefined, on: boolean) {
  const [list, setList] = useState<{ id: Preset; start: string; end: string }[]>([]);
  useEffect(() => { if (project && on) void call("period.presets", { project }).then((r) => setList(r.presets)).catch(() => setList([])); }, [project, on]);
  return list;
}
export const PRESET_ORDER: Preset[] = ["today", "yesterday", "last_7", "last_30", "this_month", "prev_month", "this_quarter", "prev_quarter", "this_year", "prev_year", "last_12_months"];

type ParamProps = { params: Param[]; onChange: (fn: (cur: Param[]) => Param[]) => void; dataUntil: string | null; project?: string; /** помнить «этот месяц»: только дашборд, его даты служба пересчитывает по «Обновить». В анализе кнопка лишь подставляет даты, иначе подпись со временем стала бы неправдой */ remember?: boolean };

export function ParamBar({ params, onChange, dataUntil, project, remember = false }: ParamProps) {
  const lang = getLang();
  const presets = usePresets(project, params.some((p) => p.type === "date_range"));
  if (params.length === 0) return null;
  // правка строится поверх последнего введённого значения: новое значение это функция от прежнего значения параметра
  const set_ = (name: string, value: ParamValue | ((old: ParamValue) => ParamValue)) => onChange((cur) => cur.map((p) => (p.name === name ? { ...p, value: typeof value === "function" ? value(p.value) : value } : p)));
  const bad = periodInvalid(params)?.name;
  return (
    <div style={{ display: "grid", gap: 10 }} role="group" aria-label={t("params.title")}>
      {params.map((p) => {
        const id = `pr-${p.name}`;
        return (
          <div key={p.name} className="row wrap">
            <label className="sm mut" htmlFor={id} style={{ minWidth: 70 }}>{paramLabel(p)}</label>
            {p.type === "date_range" && isRange(p.value) && (
              <span className="row" title={`${t("params.from")} ${formatDate(p.value.start, lang)} ${t("params.to")} ${formatDate(endToLast(p.value.end), lang)}`}>
                <span aria-hidden="true" className="mut">{t("params.from")}</span>
                <input id={id} className="inp" style={{ width: 150 }} type="date" value={p.value.start} aria-invalid={bad === p.name || undefined} aria-label={t("params.start")} onChange={(e) => set_(p.name, (old) => ({ start: e.target.value, end: (old as { end: string }).end }))} />
                <span aria-hidden="true" className="mut">{t("params.to")}</span>
                <input className="inp" style={{ width: 150 }} type="date" value={endToLast(p.value.end)} aria-invalid={bad === p.name || undefined} aria-label={t("params.last")} onChange={(e) => set_(p.name, (old) => ({ start: (old as { start: string }).start, end: lastToEnd(e.target.value) }))} />
              </span>
            )}
            {p.type === "date_range" && isRange(p.value) && presets.length > 0 && (
              <div className="presets" role="group" aria-label={t("ed.preset.title")}>
                {PRESET_ORDER.map((id) => { const q = presets.find((x) => x.id === id); if (!q) return null; const v = p.value as { start: string; end: string; preset?: Preset }; const on = remember ? v.preset === id : v.start === q.start && v.end === q.end; return (
                  <button key={id} type="button" className={`chip ${on ? "on" : ""}`} aria-pressed={on} title={`${formatDate(q.start, lang)} — ${formatDate(endToLast(q.end), lang)}`} onClick={() => set_(p.name, { start: q.start, end: q.end, ...(remember ? { preset: id } : {}) })}>{t(`ed.preset.${id}` as never)}</button>); })}
              </div>
            )}
            {p.type === "date_range" && (bad === p.name && periodProblem(params)?.kind === "missing" ? <span className="sm" style={{ color: "var(--bad)" }} role="alert">{t("params.setPeriod")}</span> : <span className="mut sm">{t("params.lastIncluded")}</span>)}
            {p.type === "date_range" && periodBeyondData(p.value, dataUntil) && <span className="sm" style={{ color: "var(--warn)" }} role="note">{t("params.dataOnlyUntil", { date: formatDate(dataUntil!, lang) })}</span>}
            {p.type === "list" && (
              <details className="st">
                <summary style={{ border: "1px solid var(--line2)", borderRadius: 8, padding: "0 10px", color: "var(--ink)" }}>{Array.isArray(p.value) ? (p.value.length ? p.value.join(", ") : t("params.none")) : String(p.value)}<Icon n="chev" /></summary>
                <div style={{ border: 0, margin: 0, padding: 4 }}>{(p.options ?? []).map((o) => (
                  <label key={o} className="chk1"><input type="checkbox" checked={Array.isArray(p.value) && p.value.includes(o)} onChange={(e) => { set_(p.name, (old) => { const cur = Array.isArray(old) ? old : []; return e.target.checked ? [...cur.filter((x) => x !== o), o] : cur.filter((x) => x !== o); }); }} />{o}</label>))}</div>
              </details>
            )}
            {p.type === "number" && <input id={id} className="inp" style={{ width: 120 }} type="number" value={String(p.value)} onChange={(e) => set_(p.name, Number(e.target.value))} />}
            {p.type === "text" && <input id={id} className="inp" style={{ width: 180 }} value={String(p.value)} onChange={(e) => set_(p.name, e.target.value)} />}
            {p.type === "boolean" && <input id={id} type="checkbox" checked={!!p.value} onChange={(e) => set_(p.name, e.target.checked)} />}
          </div>
        );
      })}
    </div>
  );
}

/** Период и отбор одной кнопкой в шапке: «1 ноя — 30 ноя 2026». Подробности в выпадающем окне; если данных за часть периода нет или период неверен, пометка остаётся на виду. */
export function ParamMenu({ params, onChange, dataUntil, project, remember }: ParamProps) {
  const lang = getLang();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);
  if (params.length === 0) return null;
  const bad = periodInvalid(params);
  const beyond = params.some((p) => p.type === "date_range" && periodBeyondData(p.value, dataUntil));
  const parts = params.map((p) => {
    if (p.type === "date_range" && isRange(p.value)) { const pr = (p.value as { preset?: Preset }).preset; return p.value.start && p.value.end ? `${pr ? t(`ed.preset.${pr}` as never) + ": " : ""}${formatDate(p.value.start, lang)} — ${formatDate(endToLast(p.value.end), lang)}` : t("params.setPeriod"); }
    if (p.type === "list") return `${paramLabel(p)}: ${Array.isArray(p.value) ? (p.value.length ? p.value.join(", ") : t("params.none")) : String(p.value)}`;
    return `${paramLabel(p)}: ${String(p.value)}`;
  });
  return (
    <span className="mw" ref={box} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); } }}>
      <button className="btn" aria-haspopup="dialog" aria-expanded={open} aria-label={`${t("params.title")}: ${parts.join(", ")}`} title={t("params.title")} onClick={() => setOpen(!open)} style={{ maxWidth: 360 }}>
        <Icon n="cal" /><span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{parts.join(" · ")}</span>{(bad || beyond) && <Dot state={bad ? "blocked" : "warning"} label={bad ? t("params.fixPeriod") : t("params.dataOnlyUntil", { date: formatDate(dataUntil!, lang) })} />}<Icon n="sw" />
      </button>
      {open && <div className="menu" role="dialog" aria-label={t("params.title")} style={{ width: 440, padding: 14 }}>
        <ParamBar params={params} onChange={onChange} dataUntil={dataUntil} project={project} remember={remember} />
      </div>}
    </span>
  );
}


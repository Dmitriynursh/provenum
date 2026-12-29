import { useEffect, useId, useRef, useState } from "react";
import type { Cell, Chart, ColorKey, ColorRule, Compare, Look, NumberFormat, ResultColumn } from "../api/types";
import { getLang, t } from "../i18n";
import { resolveColumns } from "../lib/chartOption";
import { isNumericType } from "../lib/format";
import { COLOR_KEYS, PALETTE, PALETTE_SETS, assignColors, formatLook, isPlainLook, normSort } from "../lib/look";
import { CHART_TYPES, type PlanStep, availability, mapValue, switchType, typeAvailability } from "../lib/panelRules";
import { KindGrid } from "./KindGrid";
import { currentTheme } from "./ChartView";
import { Icon } from "./kit";

type Setter = (c: Chart) => void;

function Row({ label, id, children, why }: { label: string; id?: string; children: React.ReactNode; why?: string }) {
  return (
    <div className="cf-row">
      <label htmlFor={id} className="cf-l">{label}</label>
      <div className="cf-c">{children}{why && <p className="cf-why" id={id ? `${id}-why` : undefined}>{why}</p>}</div>
    </div>
  );
}
function Group({ title, open = true, children }: { title: string; open?: boolean; children: React.ReactNode }) {
  return <details className="cf-g" open={open}><summary>{title}<Icon n="chev" /></summary><div className="cf-b">{children}</div></details>;
}

/** Цвета ряда: 8 цветов набора и «авто». Название цвета словами для читателя с экрана. */
function Swatches({ name, value, auto, onPick }: { name: string; value: ColorKey | undefined; auto: ColorKey; onPick: (k: ColorKey | undefined) => void }) {
  const th = currentTheme();
  return (
    <div className="cf-sw" role="radiogroup" aria-label={t("ed.color.of", { name })}>
      <button type="button" role="radio" aria-checked={!value} className={`sw auto ${!value ? "on" : ""}`} title={t("ed.color.auto")} onClick={() => onPick(undefined)}><i style={{ background: PALETTE[th][COLOR_KEYS.indexOf(auto)] }} /><span className="sr">{t("ed.color.auto")}</span></button>
      {COLOR_KEYS.map((k, i) => (
        <button type="button" key={k} role="radio" aria-checked={value === k} className={`sw ${value === k ? "on" : ""}`} title={t(`ed.color.${k}` as never)} onClick={() => onPick(k)}>
          <i style={{ background: PALETTE[th][i] }} />{value === k && <Icon n="chk" />}<span className="sr">{t(`ed.color.${k}` as never)}</span>
        </button>
      ))}
    </div>
  );
}

/** Готовое десятичное число строкой; недописанное («-», «5.», пусто) — null. */
export const asNumber = (s: string): string | null => { const v = s.replace(/[\s\u00a0\u202f]/g, "").replace(",", "."); return /^-?\d+(\.\d+)?$/.test(v) ? v : null; };

/**
 * Поле числа с черновиком: наружу уходит только верное значение (служба недописанное не принимает и отвергла бы всё сохранение),
 * а введённое остаётся в поле с объяснением. `problem` — чем число не годится; когда мешавшая граница изменилась, черновик досылается сам.
 */
function NumField({ value, onValue, problem, empty, label, id, placeholder }: { value: string; onValue: (v: string) => void; problem?: (v: string) => string | null; empty?: boolean; label?: string; id?: string; placeholder?: string }) {
  const [text, setText] = useState<string | null>(null); // только то, что пока нельзя отправить; null — показываем сохранённое
  const seen = useRef(value);
  const check = (s: string): string | null => { if (s.trim() === "") return empty ? null : t("ed.why.number"); const n = asNumber(s); return n === null ? t("ed.why.number") : problem?.(n) ?? null; };
  const type = (s: string) => {
    if (check(s)) { setText(s); return; }
    setText(null);
    const v = s.trim() === "" ? "" : asNumber(s)!;
    if (v !== value) onValue(v);
  };
  const bad = text !== null ? check(text) : null;
  useEffect(() => {
    if (seen.current !== value) { seen.current = value; setText(null); } // значение сменили снаружи («Отменить»): черновик больше не нужен
    else if (text !== null && !bad) type(text);
  }); // eslint-disable-line react-hooks/exhaustive-deps
  const err = `${useId()}-err`;
  return (<>
    <input id={id} className="inp" inputMode="decimal" aria-label={label} aria-invalid={bad ? true : undefined} aria-describedby={bad ? err : undefined} placeholder={placeholder} value={text ?? value}
      onChange={(e) => type(e.target.value)} />
    {bad && <p className="cf-why" id={err} role="note">{bad}</p>}
  </>);
}

const setLook = (c: Chart, patch: Partial<Look>): Chart => {
  const look: Look = { ...c.look, ...patch };
  for (const k of Object.keys(look) as (keyof Look)[]) if (look[k] === undefined || look[k] === "" || ((k === "colors" || k === "names") && Object.keys(look[k] ?? {}).length === 0)) delete look[k];
  const next: Chart = { ...c, look };
  if (isPlainLook(look) && look.horizontal !== false) delete next.look; // «не горизонтально» — это выбор: без вида одиночные столбцы ложатся набок
  return next;
};
const setFmt = (c: Chart, patch: Partial<NumberFormat>): Chart => {
  const f: NumberFormat = { ...c.look?.format, ...patch };
  for (const k of Object.keys(f) as (keyof NumberFormat)[]) if (f[k] === undefined || f[k] === "" || f[k] === false) delete f[k];
  return setLook(c, { format: Object.keys(f).length ? f : undefined });
};

/**
 * Панель настройки графика. Один компонент для шага анализа и для плитки дашборда: что показывать, как оформить, как писать числа,
 * какая цель. Каждое изменение сразу уходит наружу (onChange) и видно на графике; «Отменить» возвращает прежнее.
 */
export function ChartPanel({ heading, chart, columns, seriesValues, scope, canReset, onReset, onChange, onClose, compare: saved, onCompare: saveCompare, compareWhy, planOptions, part, sample }: {
  /** Часть панели для вкладок плитки: «data» — колонки графика, «look» — оформление. Нет — вся панель. */ part?: "data" | "look"; sample?: Cell;
  heading: string; chart: Chart; columns: ResultColumn[]; seriesValues: string[]; scope: "step" | "tile"; canReset?: boolean; onReset?: () => void; onChange: Setter; onClose?: () => void;
  compare?: Compare | null; onCompare?: (c: Compare | null) => void; compareWhy?: string | null; planOptions?: PlanStep[]; // сравнение хранится у плитки, а не у графика
}) {
  const [planAsk, setPlanAsk] = useState(false); // «план» выбран, но числа ещё нет: сохранять нечего
  const compare: Compare | null | undefined = planAsk ? { with: "plan", plan: { value: "" } } : saved;
  const onCompare = saveCompare && ((c: Compare | null) => { const blank = c?.with === "plan" && !!c.plan && "value" in c.plan && c.plan.value === ""; setPlanAsk(blank); if (!blank) saveCompare(c); });
  const uid = useId();
  const id = (n: string) => `${uid}-${n}`;
  const r = resolveColumns(chart, columns);
  const av = availability(chart, columns);
  const look = chart.look ?? {};
  const names = columns.map((c) => c.name);
  const nameCols = chart.type === "table" ? names.slice(0, 40) : [...new Set([...chart.y, ...(chart.lines ?? [])])].filter((n) => names.includes(n));
  const numeric = columns.filter((c) => isNumericType(c.type)).map((c) => c.name);
  const hist = useRef<Chart[]>([]);
  const [, bump] = useState(0);
  const cur = useRef(chart);
  useEffect(() => { cur.current = chart; }, [chart]);
  const apply = (next: Chart) => { hist.current.push(cur.current); if (hist.current.length > 40) hist.current.shift(); cur.current = next; onChange(next); bump((x) => x + 1); };
  const undo = () => { const p = hist.current.pop(); if (p) { cur.current = p; onChange(p); bump((x) => x + 1); } };
  const type = chart.type;
  const x = chart.x ?? columns[r.x]?.name ?? "";
  const colorNames = type === "pie" || type === "funnel" ? seriesValues : r.series >= 0 ? seriesValues : [...chart.y, ...(chart.lines ?? [])];
  const auto: Record<string, ColorKey> = type === "funnel" ? Object.fromEntries(colorNames.map((n) => [n, "c1"])) : assignColors(colorNames, look.colors, r.series < 0 && type !== "pie" ? colorNames[0] : undefined);
  const minV = look.yMin ?? "", maxV = look.yMax ?? "";
  const badMin = (v: string) => (av.zero && Number(v) > 0 ? t("ed.why.yMinZero") : maxV !== "" && Number(v) >= Number(maxV) ? t("ed.why.minMax") : null);
  const badMax = (v: string) => (av.zero && Number(v) < 0 ? t("ed.why.yMaxZero") : minV !== "" && Number(v) <= Number(minV) ? t("ed.why.minMax") : null);
  const fmt = look.format ?? {};
  const rules: ColorRule[] = look.rules ?? [];
  const setRule = (i: number, patch: Partial<ColorRule>) => apply(setLook(cur.current, { rules: (cur.current.look?.rules ?? []).map((q, k) => { if (k !== i) return q; const n = { ...q, ...patch }; if (n.to === undefined) delete n.to; return n; }) }));
  const why = (a: { ok: boolean; why?: string }) => (a.ok ? undefined : t(`ed.why.${a.why}` as never));
  const geo = type === "map";

  return (
    <div className="cfg" role={part ? undefined : "form"} aria-label={part ? undefined : heading}>
      {!part && <div className="cf-h">
        <div className="grow"><b>{t("ed.panel.title")}</b><div className="mut sm cf-sub" title={heading}>{heading}</div></div>
        <button className="btn sm" onClick={undo} disabled={hist.current.length === 0} title={t("ed.panel.undo.hint")}><Icon n="undo" />{t("ed.panel.undo")}</button>
        {onClose && <button className="ib" aria-label={t("ed.panel.close")} title={t("ed.panel.close")} onClick={onClose}><Icon n="x" /></button>}
      </div>}
      {part === "look" && <button className="btn sm" style={{ marginBottom: 8 }} onClick={undo} disabled={hist.current.length === 0} title={t("ed.panel.undo.hint")}><Icon n="undo" />{t("ed.panel.undo")}</button>}
      {part === "look" && scope === "tile" && (
        <div className="cf-scope">
          <p className="mut sm">{canReset ? t("ed.panel.ownView") : t("ed.panel.sameAsStep")}</p>
          {canReset && <button className="btn sm" onClick={() => { hist.current.push(cur.current); onReset?.(); bump((x2) => x2 + 1); }}>{t("ed.panel.asStep")}</button>}
        </div>
      )}
      {scope === "step" && !part && <p className="mut sm cf-scope">{t("ed.panel.stepNote")}</p>}
      {columns.length === 0 ? <p className="note" role="note">{t("ed.panel.noResult")}</p> : (<>

      {part !== "look" && <Group title={t("ed.g.data")}>
        {!part && <KindGrid types={CHART_TYPES} value={type} onPick={(k) => apply(switchType(chart, k, columns))} why={(k) => { const a = typeAvailability(k, columns); return a.ok ? null : t(`ed.why.${a.why}` as never); }} />}
        {type !== "number" && type !== "histogram" && type !== "map" && type !== "pivot" && type !== "table" && (
          <Row label={t("chart.x")} id={id("x")}><select id={id("x")} className="inp" value={x} onChange={(e) => apply({ ...chart, x: e.target.value })}>{names.map((n) => <option key={n}>{n}</option>)}</select></Row>
        )}
        {type !== "table" && type !== "pivot" && (
          <Row label={type === "histogram" ? t("ed.col.hist") : t("chart.y")}>
            <div className="cf-chk">{numeric.filter((n) => !geo || (n !== chart.lat && n !== chart.lon)).map((n) => (
              <label key={n} className="chk1"><input type="checkbox" checked={chart.y.includes(n)} onChange={(e) => {
                const on = e.target.checked;
                let y = on ? [...chart.y, n] : chart.y.filter((v) => v !== n);
                if (["number", "funnel", "waterfall", "histogram", "map"].includes(type)) y = on ? [n] : y;
                apply({ ...chart, y: y.length ? y : chart.y });
              }} />{n}</label>))}</div>
          </Row>
        )}
        {type === "pivot" && (<>
          <Row label={t("ed.pivot.rows")}><div className="cf-chk">{names.filter((n) => !numeric.includes(n)).map((n) => <label key={n} className="chk1"><input type="checkbox" checked={(chart.rows ?? []).includes(n)} onChange={(e) => apply({ ...chart, rows: e.target.checked ? [...(chart.rows ?? []), n] : (chart.rows ?? []).filter((v) => v !== n) })} />{n}</label>)}</div></Row>
          <Row label={t("ed.pivot.cols")}><div className="cf-chk">{names.filter((n) => !numeric.includes(n)).map((n) => <label key={n} className="chk1"><input type="checkbox" checked={(chart.cols ?? []).includes(n)} onChange={(e) => apply({ ...chart, cols: e.target.checked ? [...(chart.cols ?? []), n] : (chart.cols ?? []).filter((v) => v !== n) })} />{n}</label>)}</div></Row>
          <Row label={t("ed.pivot.value")} id={id("pv")}><select id={id("pv")} className="inp" value={chart.y[0] ?? ""} onChange={(e) => apply({ ...chart, y: [e.target.value] })}>{numeric.map((n) => <option key={n}>{n}</option>)}</select></Row>
        </>)}
        {type === "combo" && (
          <Row label={t("ed.combo.lines")}><div className="cf-chk">{numeric.filter((n) => !chart.y.includes(n)).map((n) => <label key={n} className="chk1"><input type="checkbox" checked={(chart.lines ?? []).includes(n)} onChange={(e) => apply({ ...chart, lines: e.target.checked ? [...(chart.lines ?? []), n] : (chart.lines ?? []).filter((v) => v !== n) })} />{n}</label>)}</div>
            <p className="cf-why">{t("ed.combo.hint")}</p></Row>
        )}
        {type === "waterfall" && (
          <Row label={t("ed.wf.total")} id={id("tot")}>
            <select id={id("tot")} className="inp" value={chart.total ?? ""} onChange={(e) => apply({ ...chart, total: e.target.value || undefined })}>
              <option value="">{t("ed.wf.totalNone")}</option>
              {seriesValues.map((n) => <option key={n}>{n}</option>)}
            </select>
          </Row>
        )}
        {type === "histogram" && (
          <Row label={t("ed.hist.bins")} id={id("bins")}><input id={id("bins")} className="inp" type="number" min={5} max={50} placeholder={t("ed.hist.auto")} value={chart.bins ?? ""} onChange={(e) => apply({ ...chart, bins: e.target.value ? Math.min(50, Math.max(5, Math.round(Number(e.target.value)))) : undefined })} /></Row>
        )}
        {geo && (<>
          <Row label={t("ed.map.place")} id={id("pl")}><select id={id("pl")} className="inp" value={chart.place ?? ""} onChange={(e) => { const n = { ...chart, place: e.target.value || undefined }; if (e.target.value) { delete n.lat; delete n.lon; } apply(n); }}><option value="">—</option>{names.filter((n) => !numeric.includes(n)).map((n) => <option key={n}>{n}</option>)}</select></Row>
          <Row label={t("ed.map.lat")} id={id("lat")}><select id={id("lat")} className="inp" value={chart.lat ?? ""} onChange={(e) => { const n = { ...chart, lat: e.target.value || undefined, place: e.target.value ? undefined : chart.place }; apply({ ...n, y: mapValue(n, columns) }); }}><option value="">—</option>{numeric.map((n) => <option key={n}>{n}</option>)}</select></Row>
          <Row label={t("ed.map.lon")} id={id("lon")}><select id={id("lon")} className="inp" value={chart.lon ?? ""} onChange={(e) => { const n = { ...chart, lon: e.target.value || undefined, place: e.target.value ? undefined : chart.place }; apply({ ...n, y: mapValue(n, columns) }); }}><option value="">—</option>{numeric.map((n) => <option key={n}>{n}</option>)}</select></Row>
        </>)}
        {(type === "line" || type === "area" || type === "stacked" || type === "bar" || type === "pie" || type === "heat") && (
          <Row label={t("chart.series")} id={id("s")}><select id={id("s")} className="inp" value={chart.series ?? ""} onChange={(e) => apply({ ...chart, series: e.target.value || undefined })}><option value="">{t("chart.series.none")}</option>{names.map((n) => <option key={n}>{n}</option>)}</select></Row>
        )}
        {["bar", "stacked", "pie"].includes(type) && (<>
          <Row label={t("ed.sort")} id={id("sort")} why={why(av.sortable)}>
            <select id={id("sort")} className="inp" value={av.sortable.ok ? normSort(chart.sort) : "query"} disabled={!av.sortable.ok} aria-describedby={av.sortable.ok ? undefined : id("sort-why")} onChange={(e) => apply({ ...chart, sort: e.target.value === "query" ? undefined : e.target.value })}>
              {(["query", "value_desc", "value_asc", "label"] as const).map((k) => <option key={k} value={k}>{t(`ed.sort.${k}` as never)}</option>)}
            </select>
          </Row>
          <Row label={t("chart.limit")} id={id("lim")}><input id={id("lim")} className="inp" type="number" min={1} value={chart.limit ?? ""} onChange={(e) => apply({ ...chart, limit: e.target.value ? Math.max(1, Math.round(Number(e.target.value))) : undefined })} /></Row>
          <Row label={t("chart.other")} why={why(av.canOther)}>
            <label className="chk1"><input type="checkbox" checked={!!chart.other && av.canOther.ok} disabled={!av.canOther.ok} onChange={(e) => apply({ ...chart, other: e.target.checked || undefined })} />{t("ed.other.on")}</label>
          </Row>
        </>)}
      </Group>}

      {part !== "data" && (<>
      {nameCols.length > 0 && (
        <Group title={t("ed.names")} open={false}>
          {nameCols.map((n, i) => (
            <Row key={n} label={n} id={id(`nm${i}`)}><input id={id(`nm${i}`)} className="inp" maxLength={80} placeholder={n} value={look.names?.[n] ?? ""} onChange={(e) => {
              const { [n]: _old, ...rest } = cur.current.look?.names ?? {};
              apply(setLook(cur.current, { names: e.target.value ? { ...rest, [n]: e.target.value } : rest }));
            }} /></Row>
          ))}
        </Group>
      )}
      {type !== "number" && type !== "table" && type !== "pivot" && (
        <Group title={t("ed.g.look")}>
          <Row label={t("ed.horizontal")} why={av.horizontal.ok ? undefined : why(av.horizontal)}>
            <label className="chk1"><input type="checkbox" disabled={!av.horizontal.ok} checked={look.horizontal ?? ((type === "bar") && chart.y.length === 1 && r.series < 0)} onChange={(e) => apply(setLook(chart, { horizontal: e.target.checked }))} />{t("ed.horizontal.on")}</label>
          </Row>
          {!["histogram", "map", "funnel", "heat"].includes(type) && (
            <Row label={t("ed.legend")} id={id("leg")}><select id={id("leg")} className="inp" value={look.legend ?? "auto"} onChange={(e) => apply(setLook(chart, { legend: e.target.value === "auto" ? undefined : (e.target.value as Look["legend"]) }))}>
              {(["auto", "bottom", "right", "none"] as const).map((k) => <option key={k} value={k}>{t(`ed.legend.${k}` as never)}</option>)}</select></Row>
          )}
          {!["map", "heat"].includes(type) && (
            <Row label={t("ed.labels")} id={id("lab")} why={look.labels === "all" ? t("ed.labels.allHint") : undefined}><select id={id("lab")} className="inp" value={look.labels ?? "none"} onChange={(e) => apply(setLook(chart, { labels: e.target.value === "none" && !look.labels ? undefined : (e.target.value as Look["labels"]) }))}>
              {(["none", "last", "all"] as const).map((k) => <option key={k} value={k}>{t(`ed.labels.${k}` as never)}</option>)}</select></Row>
          )}
          {!["pie", "funnel", "map", "heat"].includes(type) && (<>
            <Row label={t("ed.xTitle")} id={id("xt")}><input id={id("xt")} className="inp" maxLength={60} value={look.xTitle ?? ""} onChange={(e) => apply(setLook(chart, { xTitle: e.target.value }))} /></Row>
            <Row label={t("ed.yTitle")} id={id("yt")}><input id={id("yt")} className="inp" maxLength={60} value={look.yTitle ?? ""} onChange={(e) => apply(setLook(chart, { yTitle: e.target.value }))} /></Row>
            <Row label={t("ed.yMin")} id={id("ymin")} why={av.zero ? t("ed.hint.zero") : t("ed.hint.noZero")}>
              <NumField id={id("ymin")} empty value={minV} problem={badMin} placeholder={t("ed.axis.auto")} onValue={(v) => apply(setLook(cur.current, { yMin: v }))} /></Row>
            <Row label={t("ed.yMax")} id={id("ymax")}>
              <NumField id={id("ymax")} empty value={maxV} problem={badMax} placeholder={t("ed.axis.auto")} onValue={(v) => apply(setLook(cur.current, { yMax: v }))} /></Row>
          </>)}
          {colorNames.length > 0 && !["map", "heat"].includes(type) && (
            <Row label={t("tb.palette")}>
              <div className="pal">{PALETTE_SETS.map((set, i) => {
                const order = [...set, ...COLOR_KEYS.filter((k) => !set.includes(k))];
                const want: Record<string, ColorKey> = i === 0 ? {} : Object.fromEntries(colorNames.slice(0, 8).map((n, k) => [n, order[k]!]));
                return <button key={i} type="button" aria-label={t("tb.palette.n", { n: i + 1 })} aria-pressed={JSON.stringify(look.colors ?? {}) === JSON.stringify(want)} onClick={() => apply(setLook(chart, { colors: want }))}>{set.map((k) => <i key={k} style={{ background: PALETTE[currentTheme()][COLOR_KEYS.indexOf(k)] }} />)}</button>;
              })}</div>
            </Row>
            )}
          {colorNames.length > 0 && !["map", "heat"].includes(type) && (
            <Row label={t("ed.colors")}>
              <div className="cf-cols">{colorNames.slice(0, 12).map((n) => (
                <div key={n} className="cf-colrow"><span className="cf-cn" title={n}>{n}</span><Swatches name={n} value={look.colors?.[n]} auto={auto[n] ?? "c1"} onPick={(k) => { const m = { ...(look.colors ?? {}) }; if (k) m[n] = k; else delete m[n]; apply(setLook(chart, { colors: m })); }} /></div>))}
                {colorNames.length > 12 && <p className="cf-why">{t("ed.colors.more", { n: colorNames.length - 12 })}</p>}</div>
              <p className="cf-why">{t("ed.colors.hint")}</p>
            </Row>
          )}
        </Group>
      )}

      {type !== "table" && (
        <Group title={t("ed.g.numbers")}>
          {sample != null && <div className="well" role="group" aria-label={t("tb.fmt")}>{([{}, { scale: "none" }, { scale: "auto", decimals: 1 }, { scale: "auto", decimals: 0 }] as NumberFormat[]).map((f, i) => {
            const keep = fmt.unit ? { unit: fmt.unit } : {}, now = JSON.stringify({ d: fmt.decimals, s: fmt.scale, p: fmt.percent });
            return <button key={i} type="button" className="num" aria-pressed={now === JSON.stringify({ d: f.decimals, s: f.scale })} onClick={() => apply(setLook(chart, { format: Object.keys({ ...f, ...keep }).length ? { ...f, ...keep } : undefined }))}>{formatLook(sample, av.unit, f, getLang()).short}</button>;
          })}</div>}
          <Row label={t("ed.decimals")} id={id("dec")}><select id={id("dec")} className="inp" value={fmt.decimals ?? ""} onChange={(e) => apply(setFmt(chart, { decimals: e.target.value === "" ? undefined : Number(e.target.value) }))}>
            <option value="">{t("ed.decimals.auto")}</option>{[0, 1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={n}>{n}</option>)}</select></Row>
          <Row label={t("ed.scale")} id={id("sc")}><select id={id("sc")} className="inp" value={fmt.scale ?? ""} onChange={(e) => apply(setFmt(chart, { scale: (e.target.value || undefined) as NumberFormat["scale"] }))}>
            <option value="">{t("ed.scale.default")}</option>{(["auto", "none", "thousand", "million", "billion"] as const).map((k) => <option key={k} value={k}>{t(`ed.scale.${k}` as never)}</option>)}</select></Row>
          <Row label={t("ed.percent")} why={why(av.percent)}>
            <label className="chk1"><input type="checkbox" disabled={!av.percent.ok} checked={!!fmt.percent && av.percent.ok} onChange={(e) => apply(setFmt(chart, { percent: e.target.checked }))} />{t("ed.percent.on")}</label>
          </Row>
          <Row label={t("ed.unit")} id={id("unit")} why={av.unitEdit.ok ? t("ed.unit.unknown") : why(av.unitEdit)}>
            <input id={id("unit")} className="inp" maxLength={20} disabled={!av.unitEdit.ok} value={av.unitEdit.ok ? fmt.unit ?? "" : av.unit ?? ""} onChange={(e) => apply(setFmt(chart, { unit: e.target.value }))} />
          </Row>
          <p className="cf-why">{t("ed.numbers.full")}</p>
        </Group>
      )}

      {scope === "tile" && onCompare && (type === "number" || type === "line" || type === "area") && (
        <Group title={t("ed.g.compare")} open={!!compare}>
          <Row label={t("ed.cmp.with")} id={id("cmp")} why={compareWhy ?? undefined}>
            <select id={id("cmp")} className="inp" value={compare?.with ?? ""} disabled={!!compareWhy && !compare && type !== "number"} /* план период не требует */ onChange={(e) => { const v = e.target.value; onCompare(v ? { with: v as Compare["with"], ...(v === "plan" ? { plan: { value: "" } } : {}) } : null); }}>
              <option value="">{t("ed.cmp.none")}</option>
              <option value="previous" disabled={!!compareWhy}>{t("ed.cmp.previous")}</option>
              <option value="year" disabled={!!compareWhy}>{t("ed.cmp.year")}</option>
              {type === "number" && <option value="plan">{t("ed.cmp.plan")}</option>}
            </select>
          </Row>
          {compare?.with === "plan" && (
            <>
              <Row label={t("ed.cmp.planFrom")} id={id("pfrom")}>
                <select id={id("pfrom")} className="inp" value={compare.plan && "stepId" in compare.plan ? "step" : "value"} onChange={(e) => onCompare({ with: "plan", plan: e.target.value === "step" ? (() => { const f = (planOptions ?? []).find((q) => q.ok); return f ? { analysisId: f.analysisId, stepId: f.stepId, column: f.column } : { value: "" }; })() : { value: "" } })}>
                  <option value="value">{t("ed.cmp.planNumber")}</option>
                  <option value="step" disabled={!(planOptions ?? []).some((q) => q.ok)}>{t("ed.cmp.planStep")}</option>
                </select>
                {!(planOptions ?? []).some((q) => q.ok) && <p className="cf-why">{t("ed.cmp.planNoSteps")}</p>}
              </Row>
              {compare.plan && "stepId" in compare.plan ? (
                <Row label={t("ed.cmp.planStepPick")} id={id("pstep")} why={(() => { const cur = (planOptions ?? []).find((q) => compare.plan && "stepId" in compare.plan && q.stepId === compare.plan.stepId && q.analysisId === compare.plan.analysisId); return cur && !cur.ok ? t(`ed.cmp.plan.${cur.why}` as never) : undefined; })()}>
                  <select id={id("pstep")} className="inp" value={compare.plan.analysisId + "|" + compare.plan.stepId} onChange={(e) => { const q = (planOptions ?? []).find((x) => x.analysisId + "|" + x.stepId === e.target.value); if (q) onCompare({ with: "plan", plan: { analysisId: q.analysisId, stepId: q.stepId, column: q.column } }); }}>
                    {(planOptions ?? []).map((q) => <option key={q.analysisId + q.stepId} value={q.analysisId + "|" + q.stepId} disabled={!q.ok}>{q.label}{q.ok ? "" : ` — ${t(`ed.cmp.plan.${q.why}` as never)}`}</option>)}
                  </select>
                </Row>
              ) : (
                <Row label={t("ed.cmp.planValue")} id={id("pv2")} why={t("ed.cmp.planHint")}>
                  <NumField id={id("pv2")} value={compare.plan && "value" in compare.plan ? compare.plan.value : ""} onValue={(v) => onCompare({ with: "plan", plan: { value: v } })} />
                </Row>
              )}
            </>
          )}
          <p className="cf-why">{t("ed.cmp.explain")}</p>
        </Group>
      )}
      <Group title={t("ed.g.goal")} open={!!look.goal || rules.length > 0 || !!look.shade}>
        {type !== "pie" && type !== "map" && type !== "funnel" && type !== "heat" && type !== "histogram" && type !== "pivot" && (<>
          <Row label={t("ed.goal.value")} id={id("g")}><NumField id={id("g")} empty value={look.goal?.value ?? ""} onValue={(v) => { const g = cur.current.look?.goal; apply(setLook(cur.current, { goal: v ? { value: v, ...(g?.label ? { label: g.label } : {}) } : undefined })); }} /></Row>
          {look.goal && <Row label={t("ed.goal.label")} id={id("gl")}><input id={id("gl")} className="inp" maxLength={40} value={look.goal.label ?? ""} onChange={(e) => apply(setLook(chart, { goal: { value: look.goal!.value, ...(e.target.value ? { label: e.target.value } : {}) } }))} /></Row>}
        </>)}
        {(type === "heat" || type === "pivot" || type === "bar" || type === "number") && (
          <>
            <div className="cf-rules">
              {rules.map((q, i) => (
                <div key={i} className="cf-rule" role="group" aria-label={t("ed.rule.n", { n: i + 1 })}>
                  <select className="inp" aria-label={t("ed.rule.column")} value={q.column} onChange={(e) => setRule(i, { column: e.target.value })}>{numeric.map((n) => <option key={n}>{n}</option>)}</select>
                  <select className="inp" aria-label={t("ed.rule.op")} value={q.op} onChange={(e) => setRule(i, { op: e.target.value as ColorRule["op"], to: e.target.value === "between" ? q.to ?? q.value : undefined })}>{(["gt", "gte", "lt", "lte", "between"] as const).map((o) => <option key={o} value={o}>{t(`ed.rule.${o}` as never)}</option>)}</select>
                  <NumField label={t("ed.rule.value")} value={q.value} onValue={(v) => setRule(i, { value: v, ...(q.op === "between" && Number(q.to) < Number(v) ? { to: v } : {}) })} />
                  {q.op === "between" && <NumField label={t("ed.rule.to")} value={q.to ?? ""} problem={(v) => (Number(v) < Number(q.value) ? t("ed.why.ruleTo") : null)} onValue={(v) => setRule(i, { to: v })} />}
                  <select className="inp" aria-label={t("ed.rule.tone")} value={q.tone} onChange={(e) => setRule(i, { tone: e.target.value as ColorRule["tone"] })}>{(["good", "warn", "bad", "accent"] as const).map((o) => <option key={o} value={o}>{t(`ed.tone.${o}` as never)}</option>)}</select>
                  <button className="ib" aria-label={t("ed.rule.remove", { n: i + 1 })} onClick={() => apply(setLook(chart, { rules: rules.filter((_, k) => k !== i) }))}><Icon n="x" /></button>
                </div>
              ))}
            </div>
            <button className="btn sm" disabled={numeric.length === 0} onClick={() => apply(setLook(chart, { rules: [...rules, { column: chart.y[0] ?? numeric[0] ?? "", op: "gt", value: "0", tone: "good" }] }))}><Icon n="plus" />{t("ed.rule.add")}</button>
            <p className="cf-why">{t("ed.rule.hint")}</p>
            {(type === "pivot" || type === "heat") && <label className="chk1"><input type="checkbox" checked={!!look.shade} onChange={(e) => apply(setLook(chart, { shade: e.target.checked || undefined }))} />{t("ed.shade")}</label>}
          </>
        )}
        {(type === "line" || type === "area" || type === "scatter" || type === "stacked" || type === "combo" || type === "waterfall") && <p className="cf-why">{t("ed.rule.none")}</p>}
      </Group>
      </>)}
      </>)}
    </div>
  );
}

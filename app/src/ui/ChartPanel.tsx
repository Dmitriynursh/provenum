import { useEffect, useId, useRef, useState } from "react";
import type { Chart, ChartType, ColorKey, ColorRule, Compare, Look, NumberFormat, ResultColumn } from "../api/types";
import { t } from "../i18n";
import { resolveColumns } from "../lib/chartOption";
import { isNumericType } from "../lib/format";
import { COLOR_KEYS, PALETTE, assignColors, isPlainLook, normSort } from "../lib/look";
import { CHART_TYPES, type PlanStep, availability, mapValue, switchType, typeAvailability } from "../lib/panelRules";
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

const setLook = (c: Chart, patch: Partial<Look>): Chart => {
  const look: Look = { ...c.look, ...patch };
  for (const k of Object.keys(look) as (keyof Look)[]) if (look[k] === undefined || look[k] === "" || (k === "colors" && Object.keys(look.colors ?? {}).length === 0)) delete look[k];
  const next: Chart = { ...c, look };
  if (isPlainLook(look)) delete next.look;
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
export function ChartPanel({ heading, chart, columns, seriesValues, scope, canReset, onReset, onChange, onClose, compare, onCompare, compareWhy, planOptions }: {
  heading: string; chart: Chart; columns: ResultColumn[]; seriesValues: string[]; scope: "step" | "tile"; canReset?: boolean; onReset?: () => void; onChange: Setter; onClose?: () => void;
  compare?: Compare | null; onCompare?: (c: Compare | null) => void; compareWhy?: string | null; planOptions?: PlanStep[]; // сравнение хранится у плитки, а не у графика
}) {
  const uid = useId();
  const id = (n: string) => `${uid}-${n}`;
  const r = resolveColumns(chart, columns);
  const av = availability(chart, columns);
  const look = chart.look ?? {};
  const names = columns.map((c) => c.name);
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
  const minBad = av.zero && minV !== "" && Number(minV) > 0, maxBad = av.zero && maxV !== "" && Number(maxV) < 0;
  const fmt = look.format ?? {};
  const rules: ColorRule[] = look.rules ?? [];
  const setRule = (i: number, patch: Partial<ColorRule>) => apply(setLook(chart, { rules: rules.map((q, k) => (k === i ? { ...q, ...patch } : q)) }));
  const why = (a: { ok: boolean; why?: string }) => (a.ok ? undefined : t(`ed.why.${a.why}` as never));
  const geo = type === "map";

  return (
    <div className="cfg" role="form" aria-label={heading}>
      <div className="cf-h">
        <div className="grow"><b>{t("ed.panel.title")}</b><div className="mut sm cf-sub" title={heading}>{heading}</div></div>
        <button className="btn sm" onClick={undo} disabled={hist.current.length === 0} title={t("ed.panel.undo.hint")}><Icon n="undo" />{t("ed.panel.undo")}</button>
        {onClose && <button className="ib" aria-label={t("ed.panel.close")} title={t("ed.panel.close")} onClick={onClose}><Icon n="x" /></button>}
      </div>
      {scope === "tile" && (
        <div className="cf-scope">
          <p className="mut sm">{canReset ? t("ed.panel.ownView") : t("ed.panel.sameAsStep")}</p>
          {canReset && <button className="btn sm" onClick={() => { hist.current.push(cur.current); onReset?.(); bump((x2) => x2 + 1); }}>{t("ed.panel.asStep")}</button>}
        </div>
      )}
      {scope === "step" && <p className="mut sm cf-scope">{t("ed.panel.stepNote")}</p>}
      {columns.length === 0 ? <p className="note" role="note">{t("ed.panel.noResult")}</p> : (<>

      <Group title={t("ed.g.data")}>
        <Row label={t("chart.type")} id={id("type")}>
          <select id={id("type")} className="inp" value={type} onChange={(e) => apply(switchType(chart, e.target.value as ChartType, columns))}>
            {CHART_TYPES.map((k) => { const a = typeAvailability(k, columns); return <option key={k} value={k} disabled={!a.ok && k !== type}>{t(`chart.${k}` as never)}{!a.ok ? ` — ${t(`ed.why.${a.why}` as never)}` : ""}</option>; })}
          </select>
        </Row>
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
      </Group>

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
            <Row label={t("ed.yMin")} id={id("ymin")} why={minBad ? t("ed.why.yMinZero") : av.zero ? t("ed.hint.zero") : t("ed.hint.noZero")}>
              <input id={id("ymin")} className="inp" inputMode="decimal" aria-invalid={minBad || undefined} value={minV} placeholder={t("ed.axis.auto")} onChange={(e) => apply(setLook(chart, { yMin: e.target.value.replace(",", ".") }))} /></Row>
            <Row label={t("ed.yMax")} id={id("ymax")} why={maxBad ? t("ed.why.yMaxZero") : undefined}>
              <input id={id("ymax")} className="inp" inputMode="decimal" aria-invalid={maxBad || undefined} value={maxV} placeholder={t("ed.axis.auto")} onChange={(e) => apply(setLook(chart, { yMax: e.target.value.replace(",", ".") }))} /></Row>
          </>)}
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
                  <input id={id("pv2")} className="inp" inputMode="decimal" value={compare.plan && "value" in compare.plan ? compare.plan.value : ""} onChange={(e) => onCompare({ with: "plan", plan: { value: e.target.value.replace(",", ".") } })} />
                </Row>
              )}
            </>
          )}
          <p className="cf-why">{t("ed.cmp.explain")}</p>
        </Group>
      )}
      <Group title={t("ed.g.goal")} open={!!look.goal || rules.length > 0 || !!look.shade}>
        {type !== "pie" && type !== "map" && type !== "funnel" && type !== "heat" && type !== "histogram" && type !== "pivot" && (<>
          <Row label={t("ed.goal.value")} id={id("g")}><input id={id("g")} className="inp" inputMode="decimal" value={look.goal?.value ?? ""} onChange={(e) => { const v = e.target.value.replace(",", "."); apply(setLook(chart, { goal: v ? { value: v, label: look.goal?.label } : undefined })); }} /></Row>
          {look.goal && <Row label={t("ed.goal.label")} id={id("gl")}><input id={id("gl")} className="inp" maxLength={40} value={look.goal.label ?? ""} onChange={(e) => apply(setLook(chart, { goal: { value: look.goal!.value, label: e.target.value || undefined } }))} /></Row>}
        </>)}
        {(type === "heat" || type === "pivot" || type === "bar" || type === "number") && (
          <>
            <div className="cf-rules">
              {rules.map((q, i) => (
                <div key={i} className="cf-rule" role="group" aria-label={t("ed.rule.n", { n: i + 1 })}>
                  <select className="inp" aria-label={t("ed.rule.column")} value={q.column} onChange={(e) => setRule(i, { column: e.target.value })}>{numeric.map((n) => <option key={n}>{n}</option>)}</select>
                  <select className="inp" aria-label={t("ed.rule.op")} value={q.op} onChange={(e) => setRule(i, { op: e.target.value as ColorRule["op"], to: e.target.value === "between" ? q.to ?? "" : undefined })}>{(["gt", "gte", "lt", "lte", "between"] as const).map((o) => <option key={o} value={o}>{t(`ed.rule.${o}` as never)}</option>)}</select>
                  <input className="inp" aria-label={t("ed.rule.value")} inputMode="decimal" value={q.value} onChange={(e) => setRule(i, { value: e.target.value.replace(",", ".") })} />
                  {q.op === "between" && <input className="inp" aria-label={t("ed.rule.to")} inputMode="decimal" value={q.to ?? ""} onChange={(e) => setRule(i, { to: e.target.value.replace(",", ".") })} />}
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
    </div>
  );
}

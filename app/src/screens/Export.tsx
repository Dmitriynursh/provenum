import { currentStyle } from "../lib/style";
import { useEffect, useState } from "react";
import { MAX_CHART_ROWS, PAGE_ROWS, loadRows } from "../lib/allRows";
import { needsAllRows } from "../lib/chartKinds";
import { call, pickSave, toRpcError } from "../api/client";
import type { ExportPreview, RpcError } from "../api/types";
import { t, tp } from "../i18n";
import { getLang } from "../i18n";
import { chartSvg } from "../lib/exportChart";
import { unitSplit } from "../lib/chartKinds";
import { loadWorld } from "../lib/worldMap";
import { type Span, dayOf, spanOf } from "../lib/incomplete";
import { latestDataUntil } from "../lib/params";
import { mixedUnits } from "../lib/chartOption";
import { go, handleError, toast } from "../store/actions";
import { getState, useStore } from "../store/store";
import { Dialog, Empty, ErrorBox, Icon, Skeleton, Toggle } from "../ui/kit";
import { AnalysisScreen } from "./Analysis";
import { DashboardScreen } from "./Dashboard";

/** Графики для файла: плитки дашборда или шаги анализа, у которых вид не таблица и не число без оформления. id — плитка или шаг. */
async function buildCharts(project: string, what: { analysis?: string; dashboard?: string }): Promise<{ id: string; svg: string }[]> {
  const items: { id: string; chart: import("../api/types").Chart | undefined; result: import("../api/types").ResultInfo | null; span?: Span }[] = [];
  if (what.dashboard) {
    const d = await call("dashboard.get", { project, dashboard: what.dashboard });
    d.tiles.filter((x) => x.kind !== "title" && x.kind !== "text").forEach((x) => items.push({ id: x.id, chart: x.chart, result: x.result, span: spanOf(d.params, d.dataUntil) }));
  } else if (what.analysis) {
    const a = await call("analysis.get", { project, analysis: what.analysis });
    const until = latestDataUntil(getState().project?.sources ?? []);
    a.steps.filter((s) => s.kind === "sql").forEach((s) => items.push({ id: s.id, chart: s.chart, result: s.result, span: spanOf(a.params, until) }));
  }
  const out: { id: string; svg: string }[] = [];
  for (const it of items) {
    if (!it.result || !it.chart || it.chart.type === "table" || (it.chart.type === "number" && !it.chart.look)) continue;
    const page = await loadRows(project, it.result.ref, needsAllRows(it.chart) ? MAX_CHART_ROWS : PAGE_ROWS);
    if (mixedUnits(it.chart, it.result.columns) && !unitSplit(it.chart, it.result.columns, page.rows)) continue; // столбцы по колонке единицы картинкой не рисуем: длина ничего не значит
    const bins = it.chart.type === "histogram" ? await call("result.bins", { project, ref: it.result.ref, column: it.chart.y[0] ?? "", ...(it.chart.bins ? { bins: it.chart.bins } : {}) }).catch(() => null) : null;
    const wf = it.chart.type === "waterfall" ? await call("result.waterfall", { project, ref: it.result.ref, x: it.chart.x ?? "", value: it.chart.y[0] ?? "", ...(it.chart.total ? { total: it.chart.total } : {}) }).catch(() => null) : null;
    if (it.chart.type === "waterfall" && !wf) continue; // без ответа службы водопад не рисуем: в файле таблица
    if (it.chart.type === "map") await loadWorld().catch(() => undefined); // контуры стран лежат внутри программы
    const svg = chartSvg(it.chart, it.result.columns, page.rows, getLang(), { ...it.span, today: dayOf(it.result.executedAt) }, { bins, wf, truncated: it.result.truncated, total: page.total, style: currentStyle() });
    if (svg) out.push({ id: it.id, svg });
  }
  return out;
}

/** Выгрузка: диалог поверх экрана, с которого пришли. Слева лист с тем, что попадёт в файл, справа выбор. */
export function ExportScreen({ what }: { what: { analysis?: string; dashboard?: string } }) {
  const project = useStore((s) => s.project)!;
  const [format, setFormat] = useState<"html" | "xlsx">("html");
  const [prev, setPrev] = useState<ExportPreview | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const title = what.analysis ? project.analyses.find((a) => a.id === what.analysis)?.title : project.dashboards.find((d) => d.id === what.dashboard)?.title;
  const back = () => go(what.analysis ? { name: "analysis", id: what.analysis } : what.dashboard ? { name: "dashboard", id: what.dashboard } : { name: "home" });
  const load = () => {
    setPrev(null); setErr(null);
    call("export.preview", { project: project.path, what, format }).then(setPrev).catch((e) => setErr(toRpcError(e)));
  };
  useEffect(load, [format, what.analysis, what.dashboard]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    setBusy(true);
    try {
      const path = await pickSave(title ?? "Provenum", format);
      if (!path) return;
      const charts = format === "html" ? await buildCharts(project.path, what) : undefined;
      const r = await call("export.create", { project: project.path, what, format, path, includeHidden: hidden, ...(charts && charts.length ? { charts } : {}), ...(format === "html" ? { style: currentStyle() } : {}) });
      toast(t("export.saved", { path: r.path }), "ok");
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <>
      {what.analysis ? <AnalysisScreen id={what.analysis} /> : what.dashboard ? <DashboardScreen id={what.dashboard} /> : null}
      <Dialog title={t("export.title")} onClose={back} bare cls="xp">
        <div className="xg">
          <div className="xr">
            <div style={{ overflow: "auto", minHeight: 0 }}>
              <div className="row"><h2 style={{ fontSize: "var(--f17)", fontWeight: 600, letterSpacing: "-.01em" }}>{t("export.title")}</h2><span className="grow" /><button className="ib" aria-label={t("common.close")} onClick={back}><Icon n="x" /></button></div>
              <p className="mut" style={{ marginTop: 2 }}>{title}</p>
              <div className="pv" role="radiogroup" aria-label={t("export.format")}>
                <button role="radio" aria-checked={format === "html"} onClick={() => setFormat("html")}><b>{t("export.html")}</b><span className="mut sm">{t("export.html.text")}</span></button>
                <button role="radio" aria-checked={format === "xlsx"} onClick={() => setFormat("xlsx")}><b>{t("export.xlsx")}</b><span className="mut sm">{t("export.xlsx.text")}</span></button>
              </div>
              <h2 className="s" style={{ marginTop: 14 }}>{t("export.what")}</h2>
              {err && <ErrorBox error={err} onRetry={load} />}
              {!err && !prev && <Skeleton lines={3} />}
              {prev && (
                <>
                  {prev.tables.length === 0 ? <Empty title={t("export.empty.title")} text={t("export.empty.text")} /> : (
                    <ul>
                      {prev.tables.map((x, i) => (
                        <li key={i} className="row" style={{ alignItems: "flex-start", padding: "5px 0" }}><Icon n="file" /><span className="grow"><b style={{ fontWeight: 500 }}>{x.title}</b><br /><span className="mut sm">{tp("common.rows", x.rows)} · {x.columns.join(", ")}</span></span></li>
                      ))}
                    </ul>
                  )}
                  <p className="mut sm mt">{t("export.files", { files: prev.files.join(", ") })}</p>
                  {prev.warnings.slice(0, 1).map((w, i) => <p key={i} className="note warning"><Icon n="warning" /><span>{w}</span></p>)}
                  {prev.warnings.length > 1 && <details className="st" style={{ marginTop: 6 }}><summary><Icon n="chev" /><span>{t("export.warnings.more", { n: prev.warnings.length - 1 })}</span></summary><div>{prev.warnings.slice(1).map((w, i) => <p key={i} className="sm" style={{ margin: "4px 0" }}>{w}</p>)}</div></details>}
                  {prev.hiddenColumns.length > 0 && (
                    <div className="rw" style={{ gridTemplateColumns: "minmax(0,1fr) auto" }}>
                      <span><b style={{ fontWeight: 500 }}>{t("export.hidden.include")}</b><br /><span className="mut sm">{prev.hiddenColumns.join(", ")}. {hidden ? t("export.hidden.on") : t("export.hidden.off")}</span></span>
                      <Toggle on={hidden} onChange={setHidden} label={t("export.hidden.include")} />
                    </div>
                  )}
                </>
              )}
            </div>
            <div className="row">
              <button className="btn pri" disabled={busy || !prev || prev.tables.length === 0} onClick={() => void save()}><Icon n="down" />{busy ? t("common.wait") : t("export.save")}</button>
              <button className="btn quiet" onClick={back}>{t("common.back")}</button>
            </div>
          </div>
        </div>
      </Dialog>
    </>
  );
}

import { useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { Cell, Chart, Pivot, ResultColumn, ResultInfo, RpcError, State } from "../api/types";
import { getLang, t } from "../i18n";
import { formatCell } from "../lib/format";
import { formatLook, ruleFor, shadeShare } from "../lib/look";
import { openPassport } from "../store/actions";
import { ErrorBox, Skeleton } from "./kit";

const keyText = (k: Cell[], cols: ResultColumn[], names: string[], lang: "ru" | "en"): string =>
  k.map((v, i) => { const c = cols.find((x) => x.name === names[i]); return v == null ? "—" : c ? formatCell(v, c.type, lang) : String(v); }).join(" · ");

/** Сводная таблица: строки, столбцы, значение. Считает служба; итоги есть, только если они верны, иначе прочерк и причина. */
export function PivotView({ chart, result, project, state, height }: { chart: Chart; result: ResultInfo; project: string; state: State | "stale"; height?: number }) {
  const lang = getLang();
  const rows = chart.rows ?? [], cols = chart.cols ?? [], value = chart.y[0] ?? "";
  const [pv, setPv] = useState<Pivot | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const key = `${result.ref}|${rows.join(",")}|${cols.join(",")}|${value}`;
  useEffect(() => {
    let dead = false;
    setErr(null);
    if (!rows.length || !value) { setPv(null); return; }
    call("result.pivot", { project, ref: result.ref, rows, cols, value }).then((p) => { if (!dead) setPv(p); }).catch((e) => { if (!dead) setErr(toRpcError(e)); });
    return () => { dead = true; };
  }, [key, project]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!rows.length || !value) return <p className="mut sm">{t("ed.pivot.setup")}</p>;
  if (err) return <ErrorBox error={err} />;
  if (!pv) return <Skeleton lines={3} />;
  const vcol = result.columns.find((c) => c.name === value);
  const unit = vcol?.unit ?? null;
  const look = chart.look;
  const nums = pv.cells.flat().map((c) => (c == null ? NaN : Number(c))).filter((v) => Number.isFinite(v));
  const lo = Math.min(...nums), hi = Math.max(...nums);
  const fmt = look?.format?.scale || look?.format?.decimals != null ? look.format : { ...look?.format, scale: "auto" as const }; // в клетке коротко, полное число в подсказке
  const show = (v: Cell | null) => (v == null ? "" : formatLook(v, unit, fmt, lang));
  const noTotals = pv.totals == null;
  return (
    <div className="pvx" style={height ? { maxHeight: height, overflow: "auto" } : undefined}>
      <table className="pvt" aria-label={value}>
        <thead>
          <tr>
            <th scope="col" className="corner">{rows.join(" · ")}{cols.length > 0 && <span className="mut"> / {cols.join(" · ")}</span>}</th>
            {pv.cols.map((c, j) => <th key={j} scope="col" className="r">{keyText(c, result.columns, cols, lang) || value}</th>)}
            {!noTotals && cols.length > 0 && <th scope="col" className="r tot">{t("ed.pivot.total")}</th>}
          </tr>
        </thead>
        <tbody>
          {pv.rows.map((r, i) => (
            <tr key={i}>
              <th scope="row">{keyText(r, result.columns, rows, lang)}</th>
              {pv.cells[i]!.map((c, j) => {
                const mark = ruleFor(look?.rules, value, c);
                const share = look?.shade && !mark ? shadeShare(c, lo, hi) : null;
                const f = show(c);
                const at = pv.at[i]![j];
                return (
                  <td key={j} className={`r num ${mark ? `rl ${mark.rule.tone}` : ""}`} style={share != null ? { background: `color-mix(in oklab,var(--s1) ${Math.round(10 + share * 70)}%,var(--up))`, color: share > 0.6 ? "var(--onfill)" : undefined } : undefined}>
                    {c == null ? <span className="mut">—</span> : (
                      <button className="num" title={typeof f === "string" ? f : f.full} aria-label={`${keyText(r, result.columns, rows, lang)}, ${keyText(pv.cols[j]!, result.columns, cols, lang)}: ${typeof f === "string" ? f : f.full}${mark ? ", " + t(`ed.tone.${mark.tone}` as never) : ""}. ${t("passport.open")}`}
                        onClick={() => at != null && openPassport({ ref: result.ref, column: value, row: at })}>{mark ? mark.icon + " " : ""}{typeof f === "string" ? f : f.short}</button>
                    )}
                  </td>
                );
              })}
              {!noTotals && cols.length > 0 && <td className="r num tot">{formatLook(pv.totals!.rows[i], unit, fmt, lang).short}</td>}
            </tr>
          ))}
        </tbody>
        {!noTotals && rows.length > 0 && (
          <tfoot>
            <tr>
              <th scope="row">{t("ed.pivot.total")}</th>
              {pv.totals!.cols.map((c, j) => <td key={j} className="r num tot">{formatLook(c, unit, fmt, lang).short}</td>)}
              {cols.length > 0 && <td className="r num tot">{formatLook(pv.totals!.grand, unit, fmt, lang).short}</td>}
            </tr>
          </tfoot>
        )}
      </table>
      {noTotals && <p className="mut sm pvt-why" role="note"><b>{t("ed.pivot.noTotals")}</b> {pv.totalsReason ?? ""}</p>}
      {pv.more && <p className="mut sm" role="note">{t("ed.pivot.more")}</p>}
      <span className="sr">{t(`state.${state}` as never)}</span>
    </div>
  );
}

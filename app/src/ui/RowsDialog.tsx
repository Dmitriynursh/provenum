import { useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { Cell, RowsBehind, RpcError } from "../api/types";
import { getLang, t } from "../i18n";
import { formatCell, formatDecimalString } from "../lib/format";
import { Dialog, ErrorBox, Icon, Skeleton } from "./kit";

/** «Показать строки»: из каких строк посчитано число, и сошлась ли сумма (или число строк) с числом. */
export function RowsDialog({ project, target, title, onClose }: { project: string; target: { ref: string; column: string; row: number }; title: string; onClose: () => void }) {
  const [data, setData] = useState<RowsBehind | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const lang = getLang();
  useEffect(() => { void call("result.rows", { project, ...target, limit: 100 }).then(setData).catch((e) => setErr(toRpcError(e))); }, [project, target.ref, target.column, target.row]); // eslint-disable-line react-hooks/exhaustive-deps
  const fmt = (v: string) => formatDecimalString(v, lang);
  const chk = data?.check;
  return (
    <Dialog title={t("ed.rows.title", { title })} onClose={onClose} wide footer={<button className="btn pri" onClick={onClose}>{t("ed.done")}</button>}>
      {err && <ErrorBox error={err}><p className="mut sm">{t("ed.rows.cannot")}</p></ErrorBox>}
      {!data && !err && <Skeleton lines={4} />}
      {data && (
        <>
          {chk && <p className={`note ${chk.ok ? "clean" : "warning"}`} role="status"><Icon n={chk.ok ? "clean" : "warning"} /><span>{chk.ok ? t(chk.kind === "sum" ? "ed.rows.sumOk" : "ed.rows.countOk", { number: fmt(chk.number), rows: fmt(chk.rows) }) : t(chk.kind === "sum" ? "ed.rows.sumBad" : "ed.rows.countBad", { number: fmt(chk.number), rows: fmt(chk.rows) })}</span></p>}
          {!chk && data.checkNote && <p className="note not_checked" role="status"><Icon n="info" /><span>{data.checkNote}</span></p>}
          <div className="rows-wrap" tabIndex={0} role="region" aria-label={t("ed.rows.table")}>
            <table style={{ fontSize: 13 }}>
              <thead><tr>{data.columns.map((c) => <th key={c.name} className={c.type === "integer" || c.type === "decimal" ? "r" : ""}>{c.name}</th>)}</tr></thead>
              <tbody>{data.rows.map((r: Cell[], i) => <tr key={i}>{data.columns.map((c, k) => <td key={k} className={c.type === "integer" || c.type === "decimal" ? "r num" : ""}>{formatCell(r[k] ?? null, c.type, lang)}</td>)}</tr>)}</tbody>
            </table>
          </div>
          <p className="mut sm mt">{data.more ? t("ed.rows.more", { n: data.rows.length, total: fmt(String(data.total)) }) : t("ed.rows.all", { total: fmt(String(data.total)) })}</p>
        </>
      )}
    </Dialog>
  );
}

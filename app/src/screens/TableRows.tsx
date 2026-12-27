import { useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { Cell, ResultColumn, RpcError } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatCell, isNumericType } from "../lib/format";
import { latestOnly } from "../lib/lazy";
import { useStore } from "../store/store";
import { Dialog, Empty, ErrorBox, Icon, Skeleton } from "../ui/kit";

/** Сколько строк показывает «Посмотреть строки». */
export const ROWS_LIMIT = 100;

/**
 * Первые строки таблицы как есть. Таблицу не изучает, модели ничего не отправляет, в анализ не попадает.
 * Колонки, скрытые от модели, помечены: человек их видит, модель нет.
 */
export function RowsDialog({ source, table, onClose }: { source: string; table: string; onClose: () => void }) {
  const project = useStore((s) => s.project)!;
  const [res, setRes] = useState<{ columns: ResultColumn[]; rows: Cell[][]; more: boolean } | RpcError | null>(null);
  const [seq] = useState(() => latestOnly());
  const [again, setAgain] = useState(0);
  useEffect(() => {
    const mine = seq.next();
    setRes(null);
    call("table.rows", { project: project.path, source, table, limit: ROWS_LIMIT })
      .then((r) => { if (seq.isCurrent(mine)) setRes(r); })
      .catch((e) => { if (seq.isCurrent(mine)) setRes(toRpcError(e)); });
  }, [project.path, source, table, again, seq]);
  const lang = getLang();
  const ok = res && !("code" in res) ? res : null;
  const hiddenN = ok ? ok.columns.filter((c) => c.hidden).length : 0;
  return (
    <Dialog title={t("rows.title", { name: table })} onClose={onClose} cls="rowsdlg" footer={<button className="btn" onClick={onClose}>{t("common.close")}</button>}>
      <p className="mut sm">{t("rows.note")}</p>
      {hiddenN > 0 && <p className="sm" style={{ marginTop: 4 }}><Icon n="eyeoff" />{" "}{tp("rows.hiddenCols", hiddenN)}</p>}
      <div className="mt" aria-live="polite" aria-busy={res === null}>
        {res === null ? <><p className="sr">{t("rows.loading")}</p><Skeleton lines={6} /></>
          : "code" in res ? <ErrorBox error={res} onRetry={() => setAgain((n) => n + 1)} retryLabel={t("rows.retry")} />
          : res.rows.length === 0 ? <Empty title={t("rows.empty")} />
          : (
            <>
              <div className="rwt scroll" tabIndex={0} role="region" aria-label={t("rows.title", { name: table })}>
                <table>
                  <thead><tr>{res.columns.map((c) => (
                    <th key={c.name} className={isNumericType(c.type) ? "r" : ""} title={c.hidden ? t("rows.hidden.hint") : undefined}>
                      {c.name}{c.hidden && <span className="hid"><Icon n="eyeoff" /><span>{t("rows.hidden")}</span></span>}
                    </th>))}</tr></thead>
                  <tbody>{res.rows.map((r, i) => (
                    <tr key={i}>{res.columns.map((c, k) => {
                      const text = formatCell(r[k] ?? null, c.type, lang);
                      return <td key={k} className={`${isNumericType(c.type) ? "r" : ""} ${c.hidden ? "hc" : ""}`} title={text.length > 28 ? text : undefined}>{text}</td>;
                    })}</tr>))}</tbody>
                </table>
              </div>
              {res.more && <p className="mut sm mt">{t("rows.more", { n: res.rows.length })}</p>}
            </>
          )}
      </div>
    </Dialog>
  );
}

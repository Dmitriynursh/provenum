import { Fragment } from "react";
import type { Cell, ColumnType, FileInspect } from "../api/types";
import { getLang, t } from "../i18n";
import { formatCell, isNumericType, type Lang } from "../lib/format";

/** Что показать в ячейке просмотра: значение, как оно загрузится (в формате колонки), и если написанное в файле иное, исходный текст. */
export function previewCell(raw: Cell, loaded: Cell | undefined, type: ColumnType, lang: Lang): { text: string; written: string | null } {
  if (loaded === undefined) return { text: raw == null ? "" : String(raw), written: null };
  const text = formatCell(loaded, type, lang);
  const w = raw == null ? "" : String(raw);
  const same = (a: string, b: string) => a.replace(/\s/g, "") === b.replace(/\s/g, "");
  return { text, written: w !== "" && !same(w, text) ? w : null };
}

/** Между строками просмотра пропуск, если номера записей не соседние. */
export const gapBefore = (at: number[] | null, i: number): boolean => at !== null && i > 0 && at[i] !== at[i - 1]! + 1;

/** Таблица просмотра файла. Есть `loaded`: показываем то, что загрузится; строка null зачёркнута; ячейки колонок с неотвеченным вопросом остаются как в файле. */
export function FilePreview({ data, cols, waiting }: { data: FileInspect; cols: FileInspect["columns"]; waiting: Set<number> }) {
  const lang = getLang();
  const at = data.previewAt && data.previewAt.length === data.preview.length ? data.previewAt : null; // номер записи в файле у каждой строки
  return (
    <div className="scroll rt"><table>
      <thead><tr>{at && <th className="r mut" scope="col">{t("wiz.rowNo")}</th>}{cols.map((c, i) => <th key={i} className={c.include ? "" : "mut"}>{c.name}{waiting.has(i) && data.loaded && <small className="mut" style={{ display: "block", fontWeight: 400 }}>{t("wiz.waiting")}</small>}</th>)}</tr></thead>
      <tbody>
        {data.preview.map((r, i) => {
          const row = data.loaded ? data.loaded[i] : undefined;
          const skipped = data.loaded !== undefined && row === null;
          const gap = gapBefore(at, i); // строки не соседние: между ними пропуск
          return (
            <Fragment key={i}>
            {gap && <tr aria-hidden="true"><td colSpan={cols.length + 1} className="mut" style={{ textAlign: "center", padding: "0 8px", lineHeight: 1 }}>…</td></tr>}
            <tr aria-label={skipped ? t("wiz.notLoaded") : undefined} style={skipped ? { textDecoration: "line-through", opacity: 0.55 } : undefined}>
              {at && <td className="r mut" style={{ fontVariantNumeric: "tabular-nums" }}>{at[i]}</td>}
              {r.map((v, k) => {
                const num = isNumericType(cols[k]?.type ?? "text");
                const style = cols[k]?.include ? undefined : { opacity: 0.4 };
                const pending = waiting.has(k) && data.loaded !== undefined;
                const c = skipped || pending ? previewCell(v, undefined, cols[k]?.type ?? "text", lang) : previewCell(v, data.loaded ? (row?.[k] ?? null) : undefined, cols[k]?.type ?? "text", lang);
                return (
                  <td key={k} className={num && !pending ? "r" : ""} style={style}>
                    {c.text}
                    {c.written !== null && <small className="mut" style={{ display: "block", fontWeight: 400, textDecoration: "none" }}>{t("wiz.inFile", { text: c.written })}</small>}
                    {pending && !skipped && i === 0 && <small className="mut" style={{ display: "block" }}>{t("wiz.waiting")}</small>}
                  </td>
                );
              })}
              {skipped && <td><small className="mut" style={{ display: "inline-block", opacity: 1 }}>{t("wiz.notLoaded")}</small></td>}
            </tr>
            </Fragment>
          );
        })}
      </tbody>
    </table></div>
  );
}

import { useState } from "react";
import type { DashPage } from "../api/types";
import { t } from "../i18n";
import { MAX_PAGES } from "../lib/pages";
import { Icon, MoreMenu } from "./kit";

export interface PageOps { add: () => void; rename: (id: string, title: string) => void; move: (id: string, by: -1 | 1) => void; copy: (id: string) => void; remove: (id: string) => void }
/** Вкладки страниц дашборда. Стрелки ходят по вкладкам, двойной щелчок переименовывает. */
export function PageBar({ pages, page, onPage, ops }: { pages: DashPage[]; page: string; onPage: (id: string) => void; ops: PageOps | null }) {
  const [edit, setEdit] = useState<{ id: string; v: string } | null>(null);
  const cur = pages.findIndex((p) => p.id === page), p = pages[cur];
  const save = () => { if (edit && edit.v.trim()) ops?.rename(edit.id, edit.v.trim()); setEdit(null); };
  return (
    <div className="pages">
      <div role="tablist" aria-label={t("page.tabs")} className="pages-l" onKeyDown={(e) => { if (edit) return; const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0; if (!d) return; e.preventDefault(); const n = (cur + d + pages.length) % pages.length; onPage(pages[n]!.id); (e.currentTarget.children[n] as HTMLElement).focus(); }}>
        {pages.map((x) => edit?.id === x.id
          ? <input key={x.id} className="inp" autoFocus aria-label={t("page.name")} maxLength={60} value={edit.v} onChange={(e) => setEdit({ id: x.id, v: e.target.value })} onBlur={save} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); setEdit(null); } }} />
          : <button key={x.id} role="tab" aria-selected={x.id === page} tabIndex={x.id === page ? 0 : -1} onClick={() => onPage(x.id)} onDoubleClick={() => ops && setEdit({ id: x.id, v: x.title })}>{x.title}</button>)}
      </div>
      {ops && p && (<>
        <MoreMenu label={t("page.menu", { title: p.title })} items={[
          { label: t("page.rename"), run: () => setEdit({ id: p.id, v: p.title }) },
          ...(cur > 0 ? [{ label: t("page.left"), run: () => ops.move(p.id, -1) }] : []), ...(cur < pages.length - 1 ? [{ label: t("page.right"), run: () => ops.move(p.id, 1) }] : []),
          { label: t("page.copy"), run: () => ops.copy(p.id) }, { label: t("page.remove"), run: () => ops.remove(p.id), danger: true, sep: true }]} />
        <button className="ib" aria-label={t("page.add")} title={t("page.add")} disabled={pages.length >= MAX_PAGES} onClick={ops.add}><Icon n="plus" /></button></>)}
    </div>
  );
}

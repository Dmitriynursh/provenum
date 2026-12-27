import { useMemo, useState } from "react";
import type { LearnState, Source, TableInfo } from "../api/types";
import { getLang, t, tp, typeLabel } from "../i18n";
import { formatWhen } from "../lib/format";
import { isFavorite, schemaOf } from "../lib/pick";
import { Dot, Empty, Icon, MoreMenu, Skeleton, Toggle } from "../ui/kit";

/** С какого числа таблиц над списком появляется поиск. */
export const SEARCH_FROM = 10;
/** Сколько таблиц рисуется сразу: остальные по кнопке «Показать ещё» (источник на тысячи таблиц не тормозит). */
export const PAGE = 300;
/** Действия над таблицей: «Спросить» и «Посмотреть строки» на виду, остальное в меню «⋯». */
export interface TableActions {
  ask: (tb: TableInfo) => void; rows: (tb: TableInfo) => void; analysis: (tb: TableInfo) => void; build: (tb: TableInfo) => void; grant: () => void;
  fav: (key: string, on: boolean) => void;
}

/** Состояние изучения таблицы словами: ещё не изучена, изучена (когда), изучена не полностью. Неизвестное состояние от службы читается как «ещё не изучена». */
export function learnLabel(tb: Pick<TableInfo, "learned" | "learnedAt">): string {
  if (tb.learned === "yes") return tb.learnedAt ? t("lz.yes", { when: formatWhen(tb.learnedAt, getLang()) }) : t("lz.yes.short");
  if (tb.learned === "partial") return t("lz.partial");
  return t("lz.no");
}
const dotOf = (s: LearnState): "clean" | "warning" | "not_checked" => (s === "yes" ? "clean" : s === "partial" ? "warning" : "not_checked");

function Columns({ tb, source, onHide }: { tb: TableInfo; source: Source; onHide: (key: string, visible: boolean) => void }) {
  return (
    <div style={{ border: 0, margin: "0 0 10px", padding: 0 }}>
      {tb.learned === "partial" && (
        <div className="note warning" role="status" style={{ marginTop: 0 }}>
          <Icon n="warning" />
          <div className="grow">
            <p><b>{t("lz.why")}</b></p>
            <ul>{(tb.skipped ?? []).map((x, i) => <li key={i} className="sm">{x}</li>)}</ul>
          </div>
        </div>
      )}
      <div className="scroll"><table>
        <thead><tr><th>{t("sources.col.name")}</th><th>{t("sources.col.what")}</th><th>{t("sources.col.sample")}</th><th className="e">{t("sources.col.visible")}</th></tr></thead>
        <tbody>{tb.columns.map((c) => {
          const key = `${tb.name}.${c.name}`;
          const hid = source.hidden.includes(key);
          return (
            <tr key={c.name} className="h">
              <td className="mono" style={{ fontFamily: "var(--mono)", fontSize: "var(--f12)" }}>{c.name}</td>
              <td><span className="mut" title={c.typeName}>{c.note || typeLabel(c.type)}{c.unit ? `, ${c.unit}` : ""}</span></td>
              <td className="mut" style={{ maxWidth: 140, overflow: "hidden", textOverflow: "ellipsis" }}>{c.sample ?? ""}</td>
              <td><span className="row" style={{ justifyContent: "flex-end" }}>{hid && <span className="mut sm">{t("sources.col.hidden")}</span>}<Toggle on={!hid} onChange={(v) => onHide(key, v)} label={`${t("sources.col.visible")}: ${c.name}`} /></span></td>
            </tr>
          );
        })}</tbody>
      </table></div>
    </div>
  );
}

/**
 * Таблицы источника: у каждой видно, изучена ли она. Содержимое закрытой таблицы не рисуется, поэтому список из 500 таблиц не тормозит.
 * «Изучить сейчас» и «Повторить» зовут изучение одной таблицы; невыбранные при подключении лежат отдельной свёрнутой группой внизу.
 */
export function SourceTables({ source, tables, learning, onLearn, onHide, actions }: {
  source: Source; tables: TableInfo[] | null; actions: TableActions;
  /** таблица → текст хода изучения, пока оно идёт */
  learning: Record<string, string>;
  onLearn: (name: string) => void;
  onHide: (key: string, visible: boolean) => void;
}) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [groupOpen, setGroupOpen] = useState<Record<string, boolean>>({});
  const [limit, setLimit] = useState(PAGE);
  const [unselOpen, setUnselOpen] = useState(false);
  const favs = source.favorites ?? [];
  const { chosen, rest } = useMemo(() => ({ chosen: (tables ?? []).filter((x) => x.selected), rest: (tables ?? []).filter((x) => !x.selected) }), [tables]);
  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return s ? chosen.filter((x) => x.name.toLowerCase().includes(s) || x.comment.toLowerCase().includes(s)) : chosen;
  }, [chosen, q]);
  const isFile = source.kind === "file";
  // группы по схемам: у файлов и у базы с одной схемой заголовков нет, список плоский
  const groups = useMemo(() => {
    const m = new Map<string, TableInfo[]>();
    for (const tb of shown) { const k = isFile ? "" : schemaOf(tb.name); (m.get(k) ?? m.set(k, []).get(k)!).push(tb); }
    return [...m].map(([schema, items]) => ({ schema, items })).sort((a, b) => a.schema.localeCompare(b.schema, getLang()));
  }, [shown, isFile]);
  const grouped = groups.length > 1;
  const favTables = useMemo(() => (grouped ? shown.filter((x) => isFavorite(favs, x.name)) : []), [grouped, shown, favs]);
  if (!tables) return <Skeleton lines={4} />;
  if (tables.length === 0) return <Empty title={t("sources.tables.empty")} />;
  const searching = q.trim() !== "";
  const closedAll = groups.length > 6 && !searching; // много схем: сначала закрыты, открывает человек
  const gOpen = (k: string) => (k in groupOpen ? groupOpen[k]! : !closedAll);
  let drawn = 0;
  const row = (tb: TableInfo, ti: number, keyPrefix: string) => {
    drawn++;
    return <TableRow key={`${keyPrefix}${tb.name}`} tb={tb} source={source} first={ti === 0 && !searching} fav={isFavorite(favs, tb.name)} busy={tb.name in learning} progress={learning[tb.name]}
      open={open} setOpen={setOpen} onLearn={onLearn} onHide={onHide} actions={actions} />;
  };
  return (
    <div>
      <p className="mut sm" style={{ marginBottom: 4 }}>{t("lz.hint")}</p>
      <p className="mut sm" style={{ marginBottom: 8 }}>{t("sources.hidden.text")}</p>
      {chosen.length > SEARCH_FROM && (
        <div className="row" style={{ margin: "0 0 8px" }}>
          <input className="inp" style={{ maxWidth: 280 }} type="search" aria-label={t("lz.search")} placeholder={t("lz.search")} value={q} onChange={(e) => { setQ(e.target.value); setLimit(PAGE); }} />
          <span className="mut sm">{q.trim() ? `${shown.length} / ${chosen.length}` : chosen.length}</span>
        </div>
      )}
      {shown.length === 0 ? <Empty title={t("lz.search.none")} /> : (
        <>
          {favTables.length > 0 && (
            <section aria-label={t("tb.group.fav")}>
              <h3 className="sg"><Icon n="star" cls="fav" /><b>{t("tb.group.fav")}</b><span className="mut sm">{favTables.length}</span></h3>
              {favTables.slice(0, 40).map((tb, ti) => row(tb, ti + 1, "f:"))}
            </section>
          )}
          {groups.map((g) => {
            const k = g.schema || "·";
            if (!grouped) return g.items.slice(0, limit).map((tb, ti) => row(tb, ti, ""));
            const isOpen = gOpen(k);
            const schemaFav = favs.includes(`${g.schema}.*`);
            return (
              <section key={k} aria-label={g.schema}>
                <h3 className="sg">
                  <button className="sgt" aria-expanded={isOpen} onClick={() => setGroupOpen((c) => ({ ...c, [k]: !isOpen }))}><Icon n="chev" cls={isOpen ? "o" : ""} /><b>{g.schema || t("sources.title")}</b><span className="mut sm">{g.items.length}</span></button>
                  {g.schema && <button className={`sgs ${schemaFav ? "on" : ""}`} aria-pressed={schemaFav} aria-label={schemaFav ? t("pick.fav.schema.remove", { name: g.schema }) : t("pick.fav.schema.add", { name: g.schema })} title={schemaFav ? t("pick.fav.schema.remove", { name: g.schema }) : t("pick.fav.schema.add", { name: g.schema })} onClick={() => actions.fav(`${g.schema}.*`, !schemaFav)}><Icon n="star" /></button>}
                </h3>
                {isOpen && g.items.slice(0, Math.max(0, limit - drawn)).map((tb, ti) => row(tb, ti, "t:"))}
              </section>
            );
          })}
          {shown.length > limit && <p className="mt"><button className="btn" onClick={() => setLimit((n) => n + PAGE)}>{t("sources.more", { n: shown.length - limit })}</button></p>}
        </>
      )}
      {rest.length > 0 && (
        <details className="st" style={{ marginTop: 16 }} open={unselOpen} onToggle={(e) => setUnselOpen((e.currentTarget as HTMLDetailsElement).open)}>
          <summary><Icon n="chev" /><span>{tp("lz.unselected", rest.length)}</span></summary>
          {unselOpen && (
            <div>
              <p className="sm" style={{ marginBottom: 6 }}>{t("lz.unselected.hint")}</p>
              <ul>{rest.slice(0, 200).map((x) => <li key={x.name} className="sm"><span style={{ color: "var(--ink2)" }}>{x.name}</span>{x.rows != null ? <span className="mut"> · {tp("common.rows", x.rows)}</span> : null}</li>)}</ul>
            </div>
          )}
        </details>
      )}
    </div>
  );
}

function TableRow({ tb, source, first, fav, busy, progress, open, setOpen, onLearn, onHide, actions }: {
  tb: TableInfo; source: Source; first: boolean; fav: boolean; busy: boolean; progress?: string; actions: TableActions;
  open: Record<string, boolean>; setOpen: (f: (cur: Record<string, boolean>) => Record<string, boolean>) => void; onLearn: (name: string) => void; onHide: (key: string, visible: boolean) => void;
}) {
  const closed = tb.access === false;
  const isOpen = tb.name in open ? open[tb.name]! : first;
  const hiddenN = tb.columns.filter((c) => source.hidden.includes(`${tb.name}.${c.name}`)).length;
  const stop = (e: React.SyntheticEvent) => { e.preventDefault(); e.stopPropagation(); };
  return (
    <details className={`st tr ${closed ? "no" : ""}`} open={isOpen} onToggle={(e) => { const o = (e.currentTarget as HTMLDetailsElement).open; if (o !== isOpen) setOpen((cur) => ({ ...cur, [tb.name]: o })); }}>
      <summary style={{ flexWrap: "wrap", rowGap: 0 }}>
        <Icon n="chev" />
        <span style={{ flex: 1, minWidth: 0 }}><b title={tb.name} style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "var(--ink)", fontWeight: 500 }}>{tb.name}</b></span>
        {hiddenN > 0 && <time>{tp("sources.hidden.count", hiddenN)}</time>}
        <span className="row" style={{ flex: "none", gap: 6, marginLeft: "auto" }} onClick={stop}>
          <button className={`sgs ${fav ? "on" : ""}`} aria-pressed={fav} aria-label={fav ? t("tb.fav.remove", { name: tb.name }) : t("tb.fav.add", { name: tb.name })} title={fav ? t("tb.fav.remove", { name: tb.name }) : t("tb.fav.add", { name: tb.name })} onClick={() => actions.fav(tb.name, !fav)}><Icon n="star" /></button>
          {closed ? (
            <span className="stat" style={{ color: "var(--warn)" }}><Icon n="lock" />{t("tb.noAccess")}</span>
          ) : (
            <span className="stat" style={{ color: tb.learned === "partial" ? "var(--warn)" : undefined }}><span aria-hidden="true" style={{ display: "inline-flex" }}><Dot state={dotOf(tb.learned)} label="" /></span>{busy ? t("lz.running") : learnLabel(tb)}</span>
          )}
          {!closed && tb.learned !== "yes" && !busy && (
            <button className="btn" style={{ minHeight: 24, padding: "0 10px" }} onClick={() => onLearn(tb.name)}>
              {tb.learned === "partial" ? t("lz.retry") : t("lz.now")}
            </button>
          )}
          {closed && <button className="btn" style={{ minHeight: 24, padding: "0 10px" }} onClick={actions.grant}>{t("pick.grant")}</button>}
        </span>
        {/* вторая строка на всю ширину: описание слева, действия справа (видны при наведении и с клавиатуры) */}
        {(tb.comment || tb.rows != null || !closed) && (
          <span className="trow2">
            <span className="mut">{tb.comment}{tb.rows != null ? `${tb.comment ? " · " : ""}${tp("common.rows", tb.rows)}` : ""}</span>
            {!closed && (
              <span className="tact" onClick={stop}>
                <button className="btn" style={{ minHeight: 24, padding: "0 9px" }} onClick={() => actions.ask(tb)}>{t("tb.ask")}</button>
                <button className="btn quiet" style={{ minHeight: 24, padding: "0 9px" }} onClick={() => actions.rows(tb)}>{t("tb.rows")}</button>
                <MoreMenu label={t("tb.actions", { name: tb.name })} items={[{ label: t("tb.newAnalysis"), run: () => actions.analysis(tb) }, { label: t("tb.build"), run: () => actions.build(tb) }]} />
              </span>
            )}
          </span>
        )}
        {busy && <span className="mut sm" aria-live="polite" style={{ flex: "1 0 100%", paddingLeft: 24 }}>{progress || t("lz.running")}</span>}
      </summary>
      {isOpen && closed && <p className="note warning" style={{ margin: "0 0 8px 24px" }}><Icon n="lock" /><span>{t("tb.noAccess.note")}</span></p>}
      {isOpen && <Columns tb={tb} source={source} onHide={onHide} />}
    </details>
  );
}

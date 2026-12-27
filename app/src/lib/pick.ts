// Выбор данных: чистые функции списка (группы, избранное, окно прокрутки) и подсказки по @. Без экрана и без связи со службой.
import type { Source, TableCard, TableRef } from "../api/types";

export const refKey = (r: TableRef): string => `${r.source}\u0000${r.name}`;
export const sameRef = (a: TableRef, b: TableRef): boolean => a.source === b.source && a.name === b.name;

/** Схема таблицы: всё до первой точки. У файлов и таблиц без схемы пусто. */
export const schemaOf = (name: string): string => { const i = name.indexOf("."); return i > 0 ? name.slice(0, i) : ""; };
/** Имя без схемы. */
export const shortName = (name: string): string => { const i = name.indexOf("."); return i > 0 ? name.slice(i + 1) : name; };

/** В избранном сама таблица или вся её схема («схема.*»). */
export function isFavorite(favs: readonly string[], name: string): boolean {
  const s = schemaOf(name);
  return favs.includes(name) || (s !== "" && favs.includes(`${s}.*`));
}

/** Подсказка по @: слово после @ сразу перед курсором, @ в начале или после пробела. Почта вида a@b подсказку не открывает. */
export function mentionAt(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const m = /(^|[\s(])@([^\s@]*)$/.exec(before);
  if (!m) return null;
  return { start: before.length - m[2]!.length - 1, query: m[2]! };
}

export type PickRow =
  | { kind: "head"; key: string; title: string; schemaKey?: string; fav?: boolean; count: number; source: string; other: boolean }
  | { kind: "table"; key: string; card: TableCard; fav: boolean; other: boolean; closed: boolean };

/**
 * Строки списка: сначала «Избранное», потом группы по схемам (у разных источников подпись источника).
 * Таблицы не из подключённых при подключении не показываются. other — таблица из источника, отличного от выбранного.
 */
export function buildRows(cards: readonly TableCard[], sources: readonly Pick<Source, "id" | "name" | "favorites" | "kind">[], label: (source: string) => string, lockedSource: string | null): PickRow[] {
  const favsOf = (id: string) => (id === "local" ? sources.filter((s) => s.kind === "file").flatMap((s) => s.favorites ?? []) : sources.find((s) => s.id === id)?.favorites ?? []);
  const order = (id: string) => { const i = sources.findIndex((s) => s.id === id); return i < 0 ? 999 : i; };
  const isFile = (id: string) => id === "local" || sources.find((s) => s.id === id)?.kind === "file";
  const schemaIn = (c: TableCard) => (isFile(c.source) ? "" : schemaOf(c.name));
  const favOf = (c: TableCard) => (isFile(c.source) ? favsOf(c.source).includes(c.name) : isFavorite(favsOf(c.source), c.name));
  const multi = new Set(cards.map((c) => c.source)).size > 1;
  const shown = cards.filter((c) => c.selected);
  const rows: PickRow[] = [];
  const other = (src: string) => lockedSource !== null && src !== lockedSource;
  const favCards = shown.filter(favOf);
  if (favCards.length) {
    rows.push({ kind: "head", key: "h:fav", title: "", count: favCards.length, source: "", other: false });
    for (const c of favCards) rows.push({ kind: "table", key: `f:${c.source}:${c.name}`, card: c, fav: true, other: other(c.source), closed: !c.access });
  }
  const groups = new Map<string, { source: string; schema: string; items: TableCard[] }>();
  for (const c of shown) {
    const schema = schemaIn(c);
    const k = `${c.source}\u0000${schema}`;
    let g = groups.get(k);
    if (!g) groups.set(k, (g = { source: c.source, schema, items: [] }));
    g.items.push(c);
  }
  const list = [...groups.values()].sort((a, b) => order(a.source) - order(b.source) || a.schema.localeCompare(b.schema, "ru"));
  for (const g of list) {
    const base = g.schema || label(g.source);
    const title = multi && g.schema ? `${label(g.source)} · ${g.schema}` : base;
    rows.push({ kind: "head", key: `h:${g.source}:${g.schema}`, title, schemaKey: g.schema ? `${g.schema}.*` : undefined, fav: g.schema ? favsOf(g.source).includes(`${g.schema}.*`) : undefined, count: g.items.length, source: g.source, other: other(g.source) });
    for (const c of g.items) rows.push({ kind: "table", key: `t:${c.source}:${c.name}`, card: c, fav: favOf(c), other: other(c.source), closed: !c.access });
  }
  return rows;
}

/** Высоты строк и положение каждой: по ним рисуется только видимая часть списка. */
export function layout(rows: readonly PickRow[], rowH: number, headH: number): { tops: number[]; total: number } {
  const tops: number[] = [];
  let y = 0;
  for (const r of rows) { tops.push(y); y += r.kind === "head" ? headH : rowH; }
  return { tops, total: y };
}

/** Какие строки видны: двоичный поиск первой видимой и запас с обеих сторон. */
export function windowRange(tops: readonly number[], total: number, scrollTop: number, viewH: number, overscan = 6): { from: number; to: number } {
  const n = tops.length;
  if (n === 0) return { from: 0, to: 0 };
  let lo = 0, hi = n - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (tops[mid]! <= scrollTop) lo = mid; else hi = mid - 1; }
  let end = lo;
  while (end < n && tops[end]! < scrollTop + viewH) end++;
  void total;
  return { from: Math.max(0, lo - overscan), to: Math.min(n, end + overscan) };
}

/** Следующая выбираемая строка по стрелке: заголовки пропускаются, на концах список не зацикливается. */
export function nextIndex(rows: readonly PickRow[], from: number, dir: 1 | -1): number {
  let i = from + dir;
  while (i >= 0 && i < rows.length && rows[i]!.kind === "head") i += dir;
  return i >= 0 && i < rows.length ? i : from;
}
export const firstIndex = (rows: readonly PickRow[]): number => rows.findIndex((r) => r.kind === "table");
/** Первая таблица, которую можно отметить: Enter сразу после @ берёт её, а не закрытую. */
export const firstPickable = (rows: readonly PickRow[]): number => { const i = rows.findIndex((r) => r.kind === "table" && !r.closed && !r.other); return i >= 0 ? i : firstIndex(rows); };

/** Можно ли отметить таблицу: есть право и она из того же источника, что уже выбранные. */
export function canPick(row: Extract<PickRow, { kind: "table" }>): boolean {
  return !row.closed && !row.other;
}

/** Готовый текст запроса «Новый анализ»: выборка с перечисленными колонками и пределом. */
export function selectSql(table: string, columns: readonly string[], limit = 1000): string {
  const q = (id: string) => (/^[a-z_][a-z0-9_]*$/.test(id) ? id : `"${id.replace(/"/g, '""')}"`);
  const from = table.split(".").map(q).join(".");
  return `SELECT ${columns.map(q).join(", ")}\nFROM ${from}\nLIMIT ${limit}`;
}

/** Источник, в котором хранится избранное таблицы: у файлов все таблицы «local», избранное лежит у первого файла проекта. */
export function favoriteHome(sources: readonly Pick<Source, "id" | "kind">[], source: string): string | null {
  if (source === "local") return sources.find((s) => s.kind === "file")?.id ?? null;
  return sources.some((s) => s.id === source) ? source : null;
}

// Страницы дашборда. Пустой список страниц — обычный дашборд в одну страницу, как до 0.5.0. Чистые функции.
import type { DashPage, Tile } from "../api/types";

export const MAX_PAGES = 30;
export const pageOf = (x: Pick<Tile, "page">, pages: DashPage[]): string | undefined => (pages.length ? (pages.some((p) => p.id === x.page) ? x.page : pages[0]!.id) : undefined);
export const tilesOn = <T extends Pick<Tile, "page">>(tiles: T[], pages: DashPage[], page: string | undefined): T[] => (pages.length ? tiles.filter((x) => pageOf(x, pages) === page) : tiles);

export const newId = (prefix: string, taken: Iterable<string>): string => { const s = new Set(taken); let n = s.size + 1; while (s.has(`${prefix}${n}`)) n++; return `${prefix}${n}`; };
interface Doc { tiles: Tile[]; pages: DashPage[] }

/** Первая добавленная страница превращает нынешний дашборд в страницу 1. */
export function addPage(d: Doc, first: string, title: string): Doc & { page: string } {
  const pages = d.pages.length ? d.pages : [{ id: "p1", title: first }];
  const id = newId("p", pages.map((p) => p.id));
  return { tiles: d.tiles.map((x) => ({ ...x, page: pageOf(x, pages) })), pages: [...pages, { id, title }], page: id };
}
export const renamePage = (d: Doc, id: string, title: string): Doc => ({ ...d, pages: d.pages.map((p) => (p.id === id ? { ...p, title } : p)) });
export function movePage(d: Doc, id: string, by: -1 | 1): Doc {
  const i = d.pages.findIndex((p) => p.id === id), j = i + by;
  if (i < 0 || j < 0 || j >= d.pages.length) return d;
  const tiles = d.tiles.map((x) => ({ ...x, page: pageOf(x, d.pages) })); // плитка без страницы жила на первой: закрепляем до перестановки
  const pages = [...d.pages]; [pages[i], pages[j]] = [pages[j]!, pages[i]!];
  return { tiles, pages };
}
/** Копия страницы: плитки ссылаются на те же расчёты, как и копия дашборда. */
export function copyPage(d: Doc, id: string, title: string): Doc & { page: string } {
  const page = newId("p", d.pages.map((p) => p.id));
  const taken = d.tiles.map((x) => x.id);
  const tiles = d.tiles.map((x) => ({ ...x, page: pageOf(x, d.pages) }));
  const copies = tiles.filter((x) => x.page === id).map((x) => { const n = newId("t", taken); taken.push(n); return { ...x, id: n, page }; });
  const i = d.pages.findIndex((p) => p.id === id);
  return { tiles: [...tiles, ...copies], pages: [...d.pages.slice(0, i + 1), { id: page, title }, ...d.pages.slice(i + 1)], page };
}
export function removePage(d: Doc, id: string): Doc {
  const tiles = d.tiles.filter((x) => pageOf(x, d.pages) !== id).map((x) => ({ ...x, page: pageOf(x, d.pages) }));
  return { tiles, pages: d.pages.filter((p) => p.id !== id) };
}
/**
 * Вернуть удалённое («Отменить»), не трогая того, что человек сделал после удаления: добавляются только убранные плитки и страница.
 * Номер успели занять — возвращённая плитка получает новый.
 */
export function putBack(cur: Doc, was: Doc, ids: string[], pageId?: string): Doc & { back: string[]; page?: string } {
  let pages = cur.pages, page: string | undefined;
  const gone = pageId ? was.pages.find((p) => p.id === pageId) : undefined;
  if (gone) {
    page = cur.pages.some((p) => p.id === gone.id) ? newId("p", cur.pages.map((p) => p.id)) : gone.id;
    const at = Math.min(was.pages.indexOf(gone), cur.pages.length);
    pages = [...cur.pages.slice(0, at), { ...gone, id: page }, ...cur.pages.slice(at)];
  }
  const tiles = cur.tiles.map((x) => ({ ...x, page: pageOf(x, cur.pages) })), taken = tiles.map((x) => x.id), back: string[] = [];
  for (const x of was.tiles) {
    if (!ids.includes(x.id)) continue;
    const id = taken.includes(x.id) ? newId("t", [...taken, ...ids]) : x.id;
    taken.push(id); back.push(id);
    tiles.push({ ...x, id, page: page ?? pageOf(x, pages) });
  }
  return { tiles, pages, back, page };
}

type At = Tile["at"];
/** Убрать пустые строки сетки: после удаления и перестановки дырок не остаётся. */
export function tidy<T extends { at: At }>(tiles: T[]): T[] {
  const used = new Set(tiles.flatMap((x) => Array.from({ length: x.at.h }, (_, i) => x.at.y + i)));
  const rows = [...used].sort((a, b) => a - b);
  return tiles.map((x) => { const y = rows.indexOf(x.at.y); return y === x.at.y ? x : { ...x, at: { ...x.at, y } }; });
}
/** Дашборд прежней версии: числа стояли в высоких плитках, а показывались полосой сверху. Полосу из одних чисел сжимаем, пустоты убираем. */
export function adopt<T extends { at: At }>(tiles: T[], isNumber: (x: T) => boolean): T[] {
  const out = tiles.map((x) => {
    if (!isNumber(x) || x.at.h <= 2) return x;
    const mates = tiles.filter((q) => q !== x && q.at.y < x.at.y + x.at.h && x.at.y < q.at.y + q.at.h);
    return mates.every((q) => isNumber(q) && q.at.y === x.at.y) ? { ...x, at: { ...x.at, h: 2 } } : x;
  });
  return tidy(out);
}

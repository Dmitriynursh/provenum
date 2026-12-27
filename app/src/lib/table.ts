// Прокрутка больших таблиц: страницы по запросу, высота ограничена, чтобы миллион строк не ломал браузер.

export const ROW_H = 30;
export const PAGE_SIZE = 200;
export const MAX_SCROLL_H = 10_000_000;

export function contentHeight(total: number, rowH = ROW_H): number {
  return Math.min(total * rowH, MAX_SCROLL_H);
}

/**
 * Какие строки видны при данной прокрутке. Слой строк «липкий» (sticky), shift сдвигает его вверх.
 * При сжатой высоте прокрутка отображается на номер строки пропорционально, сдвиг нулевой.
 */
export function visibleRange(scrollTop: number, viewH: number, total: number, rowH = ROW_H, overscan = 6) {
  if (total <= 0) return { first: 0, last: 0, shift: 0, topRow: 0 };
  const perView = Math.ceil(viewH / rowH) + 1;
  const full = total * rowH;
  let topRow: number;
  let sub = 0;
  if (full <= MAX_SCROLL_H) {
    topRow = Math.floor(scrollTop / rowH);
    sub = scrollTop - topRow * rowH;
  } else {
    const maxScroll = Math.max(1, MAX_SCROLL_H - viewH);
    const ratio = Math.min(1, Math.max(0, scrollTop / maxScroll));
    topRow = Math.floor(ratio * Math.max(0, total - perView + 1));
  }
  const first = Math.max(0, topRow - overscan);
  const last = Math.min(total, topRow + perView + overscan);
  return { first, last, shift: (topRow - first) * rowH + sub, topRow };
}

export function pagesFor(first: number, last: number, pageSize = PAGE_SIZE): number[] {
  if (last <= first) return [];
  const a = Math.floor(first / pageSize);
  const b = Math.floor((last - 1) / pageSize);
  const out: number[] = [];
  for (let p = a; p <= b; p++) out.push(p);
  return out;
}

export function toTsv(header: string[], rows: string[][]): string {
  const esc = (s: string) => (/[\t\n\r"]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  return [header, ...rows].map((r) => r.map(esc).join("\t")).join("\n");
}

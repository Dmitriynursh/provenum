// Все строки результата для графика: страницами, до предела. Сверх предела честно говорим, что показана часть.
import { resultPage } from "../api/pages";
import type { Cell } from "../api/types";

export const PAGE_ROWS = 1000; // предел страницы у службы
export const MAX_CHART_ROWS = 10_000;

export async function loadRows(project: string, ref: string, want: number): Promise<{ rows: Cell[][]; index: number[]; total: number }> {
  const first = await resultPage({ project, ref, offset: 0, limit: Math.min(want, PAGE_ROWS) });
  const rows = first.rows.slice(), index = first.index.slice();
  while (rows.length < Math.min(want, first.total)) {
    const p = await resultPage({ project, ref, offset: rows.length, limit: Math.min(PAGE_ROWS, want - rows.length) });
    if (p.rows.length === 0) break;
    rows.push(...p.rows); index.push(...p.index);
  }
  return { rows, index, total: first.total };
}

// Сетка дашборда: 12 колонок. Плитки не налезают друг на друга: мешающие сдвигаются вниз.
export interface Box { x: number; y: number; w: number; h: number }
export interface Placed extends Box { id: string }
export const COLS = 12;

export const clampBox = (b: Box): Box => {
  const w = Math.min(COLS, Math.max(2, Math.round(b.w)));
  const h = Math.max(2, Math.round(b.h));
  return { w, h, x: Math.min(COLS - w, Math.max(0, Math.round(b.x))), y: Math.max(0, Math.round(b.y)) };
};
const hit = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

/** Расставить плитки: двигаемая остаётся на месте, остальные уходят вниз по порядку сверху вниз. */
export function resolve(tiles: Placed[], movedId: string): Placed[] {
  const out = tiles.map((t) => ({ ...t, ...clampBox(t) }));
  const moved = out.find((t) => t.id === movedId);
  const fixed: Placed[] = moved ? [moved] : [];
  const rest = out.filter((t) => t.id !== movedId).sort((a, b) => a.y - b.y || a.x - b.x);
  for (const t of rest) {
    while (fixed.some((f) => hit(f, t))) t.y += 1;
    fixed.push(t);
  }
  return out;
}

export function nextFreeY(tiles: Box[]): number {
  return tiles.reduce((m, t) => Math.max(m, t.y + t.h), 0);
}

// Плитки дашборда: что уходит в службу при сохранении и куда встаёт новая плитка.
import type { Tile } from "../api/types";
import { COLS, type Box } from "./grid";

export type TileSave = Pick<Tile, "id" | "stepId" | "analysisId" | "title" | "at" | "params" | "ignores" | "kind" | "text" | "view" | "compare" | "page" | "main">;
/** Все поля плитки, которые хранятся в файле: текст, свой вид и сравнение не теряются, когда сохранение идёт из другого экрана. */
export const toSave = (x: Tile): TileSave => ({
  id: x.id, stepId: x.stepId, analysisId: x.analysisId, title: x.title, at: x.at, params: x.params, ignores: x.ignores,
  ...(x.kind && x.kind !== "step" ? { kind: x.kind, text: x.text ?? "" } : {}), view: x.view ?? null, compare: x.compare ?? null, ...(x.page ? { page: x.page } : {}), main: !!x.main,
});

const hit = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
/** Первое свободное место сверху вниз и слева направо, куда плитка w×h помещается целиком. */
export function firstFree(tiles: Box[], w: number, h: number): { x: number; y: number } {
  const ww = Math.min(COLS, w);
  for (let y = 0; ; y++) for (let x = 0; x + ww <= COLS; x++) if (!tiles.some((t) => hit(t, { x, y, w: ww, h }))) return { x, y };
}

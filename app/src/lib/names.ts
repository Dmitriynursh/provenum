// Подписи колонок словами человека (`look.names`): меняется только то, что показано. Данные, паспорт и отбор идут по настоящим именам.
import type { Chart, ResultColumn } from "../api/types";

/** Подпись колонки. Подпись, совпавшая с другой колонкой или подписью, не берётся: две одинаковые в легенде не различить. */
export function namer(chart: Chart | undefined, columns: ResultColumn[]): (name: string) => string {
  const names = chart?.look?.names;
  if (!names) return (n) => n;
  const shown = columns.map((c) => names[c.name]?.trim() || c.name);
  const map = new Map(columns.map((c, i) => [c.name, shown.filter((s) => s === shown[i]).length === 1 ? shown[i]! : c.name]));
  return (n) => map.get(n) ?? n;
}

/** График и колонки с подписями вместо имён: рисующий код о подписях не знает. */
export function named(chart: Chart, columns: ResultColumn[]): { chart: Chart; columns: ResultColumn[] } {
  if (!chart.look?.names) return { chart, columns };
  const f = namer(chart, columns);
  const one = (v: string | undefined) => (v === undefined ? undefined : f(v));
  const out: Chart = { ...chart, y: chart.y.map(f) };
  for (const k of ["x", "key", "series", "place", "lat", "lon"] as const) if (chart[k] !== undefined) out[k] = one(chart[k]);
  for (const k of ["lines", "rows", "cols"] as const) if (chart[k]) out[k] = chart[k]!.map(f);
  const { names: _names, ...look } = chart.look;
  out.look = { ...look, ...(look.colors ? { colors: Object.fromEntries(Object.entries(look.colors).map(([k, v]) => [f(k), v])) } : {}), ...(look.rules ? { rules: look.rules.map((r) => ({ ...r, column: f(r.column) })) } : {}) };
  return { chart: out, columns: columns.map((c) => ({ ...c, name: f(c.name) })) };
}

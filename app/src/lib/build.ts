// Окно «Собрать дашборд»: начальный выбор из предложения службы и план сборки. Чистые функции, без экрана.
import type { Agg, BuildOptions, BuildPlan, Grain } from "../api/types";
import { defaultPeriod } from "./params";

export const MAX_MEASURES = 6;
export const MAX_DIMS = 3;
export const GRAINS: Grain[] = ["day", "week", "month", "quarter", "year"];
/** Число строк — показатель самого окна: службе он уходит как column: null. */
export const ROWS = "";

export interface BuildState {
  title: string;
  measures: Record<string, Agg | null>; // колонка → функция; null — не выбран. ROWS — число строк
  date: string | null; grain: Grain | null;
  start: string; last: string; // период: первый и последний день включительно (в службу уходит конец «не входит»)
  dims: string[];
}

/** Последние полные 12 месяцев до «данные по»: конец — первое число месяца после последнего полного. Неизвестное «данные по» — пусто. */
export function lastYear(dataUntil: string | null | undefined): { start: string; end: string } | null {
  const p = defaultPeriod(dataUntil);
  if (!p) return null;
  const [y, m] = p.end.split("-").map(Number) as [number, number];
  return { start: `${y - 1}-${String(m).padStart(2, "0")}-01`, end: p.end };
}

/** Что отмечено сразу: то, что предложила служба; нет предложенных показателей — число строк. Неизвестная функция от службы заменяется первой из допустимых. */
export function initialState(o: BuildOptions, dataUntil: string | null | undefined): BuildState {
  const measures: Record<string, Agg | null> = {};
  let n = 0;
  for (const m of o.measures) {
    if (m.suggested && n < MAX_MEASURES) { measures[m.column] = m.aggs.includes(m.agg) ? m.agg : m.aggs[0] ?? "sum"; n++; }
  }
  if (n === 0) measures[ROWS] = "count";
  const d = o.dates[0] ?? null;
  const until = d?.until ?? dataUntil ?? null;
  const per = d ? lastYear(until) : null;
  const dims = o.dims.filter((x) => x.suggested).slice(0, MAX_DIMS).map((x) => x.column);
  return {
    title: o.title, measures, date: d?.column ?? null, grain: d ? o.grain ?? "month" : null,
    start: per?.start ?? "", last: per ? addDay(per.end, -1) : "", dims,
  };
}

function addDay(iso: string, n: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + n)).toISOString().slice(0, 10);
}

export const chosenMeasures = (s: BuildState): string[] => Object.entries(s.measures).filter(([, a]) => a).map(([c]) => c);

/** Период верный: оба конца есть и конец не раньше начала. Без даты периода нет. */
export function periodOk(s: BuildState): boolean {
  if (!s.date) return true;
  return !!s.start && !!s.last && s.last >= s.start;
}

/** План для службы. Конец периода не входит, поэтому последний день включительно сдвигается на день. */
export function toPlan(s: BuildState): BuildPlan {
  return {
    date: s.date, grain: s.date ? s.grain ?? "month" : null,
    period: s.date && s.start && s.last ? { start: s.start, end: addDay(s.last, 1) } : null,
    measures: chosenMeasures(s).map((c) => ({ column: c === ROWS ? null : c, agg: s.measures[c]! })),
    dims: s.dims,
  };
}

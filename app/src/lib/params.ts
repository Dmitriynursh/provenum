import type { Param, ParamValue } from "../api/types";

/** Откуда считать новый запрос: первая база; если есть только файлы, то общий источник «local» (таблицы файлов живут в проекте). */
export function defaultSource(sources: { id: string; kind: string }[]): string | undefined {
  return sources.find((s) => s.kind !== "file")?.id ?? (sources.length ? "local" : undefined);
}

/** Имена {{параметров}} в тексте запроса, без повторов. */
export function paramNames(sql: string): string[] {
  const out: string[] = [];
  for (const m of sql.matchAll(/\{\{\s*([^{}\s]+?)\s*\}\}/g)) {
    const base = m[1]!.split(".")[0]!;
    if (!out.includes(base)) out.push(base);
  }
  return out;
}

/** Имя параметра в SQL: латинские буквы, цифры и _, первой буква. Это правило службы. */
export const PARAM_NAME = /^[A-Za-z][A-Za-z0-9_]*$/;

/** Имена из текста запроса, которые не подходят по правилу. */
export function invalidParamNames(sql: string): string[] {
  return paramNames(sql).filter((n) => !PARAM_NAME.test(n));
}

const p2 = (n: number) => String(n).padStart(2, "0");
const ymd = (y: number, m: number) => `${y + Math.floor((m - 1) / 12)}-${p2(((m - 1) % 12 + 12) % 12 + 1)}-01`;

/**
 * Период по умолчанию. Известна дата, по которую есть данные: последний полный месяц до неё (если это последний день месяца, то он сам).
 * Дата не известна: периода нет (null), поля остаются пустыми, человек указывает их сам. Конец периода не входит.
 */
export function defaultPeriod(dataUntil?: string | null): { start: string; end: string } | null {
  const m = dataUntil ? /^(\d{4})-(\d{2})-(\d{2})/.exec(dataUntil) : null;
  if (!m) return null;
  let y = Number(m[1]), mo = Number(m[2]);
  const last = new Date(Date.UTC(y, mo, 0)).getUTCDate();
  if (Number(m[3]) < last) mo -= 1; // месяц ещё не закончился: берём предыдущий
  return { start: ymd(y, mo), end: ymd(y, mo + 1) };
}

/** Последняя из известных дат «данные по», по всем источникам. */
export function latestDataUntil(sources: { dataUntil: string | null }[]): string | null {
  const all = sources.map((s) => s.dataUntil).filter((x): x is string => !!x);
  return all.length ? all.sort().at(-1)! : null;
}

export function defaultParam(name: string, dataUntil?: string | null): Param {
  if (name === "period") return { name, type: "date_range", value: defaultPeriod(dataUntil) ?? { start: "", end: "" } };
  return { name, type: "text", value: "" };
}

export function isRange(v: ParamValue): v is { start: string; end: string } {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** Добавить параметры, которые встретились в тексте, но не описаны. */
export function withMissing(sql: string, params: Param[], dataUntil?: string | null): Param[] {
  const have = new Set(params.map((p) => p.name));
  const extra = paramNames(sql).filter((n) => !have.has(n)).map((n) => defaultParam(n, dataUntil));
  return extra.length ? [...params, ...extra] : params;
}

/** Запросу нужен период, которого в анализе ещё нет: перед запуском стоит узнать, по какую дату есть данные. */
export function needsPeriod(sql: string, params: Param[]): boolean {
  return paramNames(sql).includes("period") && !params.some((p) => p.name === "period");
}

/** «o.ordered_at» из запроса: псевдоним таблицы человеку ничего не говорит, оставляем имя колонки. */
export const periodColumn = (c: string): string => c.replace(/^.*\./, "");

// --- Период для человека включает последний день. В службе и в SQL граница прежняя: {{p.end}} это первый день после периода. Перевод только здесь. ---

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Сдвиг даты ГГГГ-ММ-ДД на n дней. Считается по календарю в UTC, поэтому пояс браузера на результат не влияет. */
export function addDays(iso: string, n: number): string {
  const m = DAY.exec(iso);
  if (!m) return iso;
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + n)).toISOString().slice(0, 10);
}

/** Граница из службы (первый день после периода) в последний день периода, как его видит человек. Пустое остаётся пустым. */
export const endToLast = (end: string): string => (DAY.test(end) ? addDays(end, -1) : end);

/** Последний день, введённый человеком, в границу для службы. */
export const lastToEnd = (last: string): string => (DAY.test(last) ? addDays(last, 1) : last);

/** Период уходит за последнюю дату, по которую есть данные: тогда неполный месяц легко принять за спад. */
export function periodBeyondData(value: unknown, dataUntil: string | null | undefined): boolean {
  if (!dataUntil || typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const end = (value as { end?: string }).end;
  return !!end && endToLast(end) > dataUntil.slice(0, 10);
}

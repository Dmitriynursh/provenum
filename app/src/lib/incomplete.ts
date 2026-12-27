// Неполные отрезки времени на графике: последняя неделя, где данных на один день, не должна выглядеть обвалом.
// Только по колонке с доказанным шагом (dateStep): без него ничего не угадываем. Даты строками ГГГГ-ММ-ДД, конец периода не входит.
import type { Param } from "../api/types";
import { formatDate, type Lang } from "./format";
import { t, tp } from "../i18n";

export type DateStep = "year" | "quarter" | "month" | "week" | "day";
export interface Span { start?: string | null; end?: string | null; dataUntil?: string | null }
export type Reason = "data" | "start" | "end";
export interface Segment { start: string; last: string; reasons: Reason[] }

const day = (iso: string): number => { const [y, m, d] = iso.slice(0, 10).split("-").map(Number); return Date.UTC(y!, m! - 1, d!); };
const iso = (ms: number): string => new Date(ms).toISOString().slice(0, 10);
const DAY = 86_400_000;

/** Последний день отрезка, который начинается в `start` (начало отрезка уже обрезано запросом: date_trunc). */
export function lastDay(start: string, step: DateStep): string {
  const s = day(start), d = new Date(s);
  if (step === "day") return start.slice(0, 10);
  if (step === "week") return iso(s + 6 * DAY);
  const months = step === "month" ? 1 : step === "quarter" ? 3 : 12;
  return iso(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + months, 1) - DAY);
}

/**
 * Для каждого значения x: описание неполного отрезка или null.
 * Неполный, если его последний день позже последнего дня данных, либо он начинается раньше начала периода, либо кончается позже последнего дня периода.
 * Не знаем границу (нет dataUntil или периода) — по ней не помечаем.
 */
export function incompleteSegments(values: (string | null | undefined)[], step: DateStep | undefined, span: Span): (Segment | null)[] {
  if (!step || step === "day") return values.map(() => null); // день не делится: неполным по датам не бывает
  return values.map((v) => {
    if (typeof v !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(v)) return null;
    const start = v.slice(0, 10), last = lastDay(start, step), reasons: Reason[] = [];
    if (span.dataUntil && day(last) > day(span.dataUntil)) reasons.push("data");
    if (span.start && day(start) < day(span.start)) reasons.push("start");
    if (span.end && day(last) >= day(span.end)) reasons.push("end");
    return reasons.length ? { start, last, reasons } : null;
  });
}

/** Одна строка под графиком: «Неполная неделя с 29.07.2024: данные по 29.07.2024». Нет неполных — пусто. */
export function incompleteNote(segs: (Segment | null)[], step: DateStep | undefined, span: Span, lang: Lang): string {
  const list = segs.filter((s, i): s is Segment => !!s && segs.findIndex((q) => q?.start === s.start) === i); // у каждого ряда свои строки, отрезок времени один
  if (!step || list.length === 0) return "";
  const why = (s: Segment): string => (s.reasons.includes("data") ? ["data" as Reason] : s.reasons).map((r) => (r === "data" ? t("incomplete.data", { date: formatDate(span.dataUntil!, lang) })
    : r === "start" ? t("incomplete.start", { date: formatDate(span.start!, lang) })
      : t("incomplete.end", { date: formatDate(iso(day(span.end!) - DAY), lang) }))).join(", ");
  if (list.length === 1) return `${t(`incomplete.one.${step}` as never, { from: formatDate(list[0]!.start, lang) })}: ${why(list[0]!)}`;
  return `${tp(`incomplete.many.${step}` as never, list.length)}: ${list.map((s) => `${t("incomplete.from", { date: formatDate(s.start, lang) })} (${why(s)})`).join("; ")}`;
}

/** Границы расчёта для графика: первый период из параметров (конец не входит) и последний день данных. */
export function spanOf(params: Param[] | undefined, dataUntil: string | null | undefined): Span {
  const p = params?.find((x) => x.type === "date_range" && typeof x.value === "object" && x.value !== null && !Array.isArray(x.value));
  const v = p?.value as { start?: string; end?: string } | undefined;
  return { start: v?.start || null, end: v?.end || null, dataUntil: dataUntil ?? null };
}

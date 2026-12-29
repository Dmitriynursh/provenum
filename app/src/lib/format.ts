// Числа и даты по языку. Точные числа приходят строкой: полное значение собираем из строки, без Number.
import type { Cell, ColumnType } from "../api/types";

export type Lang = "ru" | "en";

const MINUS = "\u2212";
const NBSP = "\u00a0";

/** Разбор десятичной строки вида "-1234567.80". Не десятичная строка даёт null. */
export function splitDecimal(s: string): { neg: boolean; int: string; frac: string } | null {
  const m = /^\s*([+-]?)(\d+)(?:\.(\d+))?\s*$/.exec(s);
  if (!m) return null;
  return { neg: m[1] === "-", int: m[2]!.replace(/^0+(?=\d)/, ""), frac: m[3] ?? "" };
}

/** Полное значение без потери знаков: группы цифр и десятичный знак по языку. */
/** Округление десятичной строки до n знаков после запятой: половина от нуля, без Number, с переносом разряда. */
export function roundDecimal(p: { int: string; frac: string }, n: number): { int: string; frac: string } {
  if (p.frac.length <= n) return { int: p.int, frac: p.frac };
  const keep = p.int + p.frac.slice(0, n);
  const up = p.frac.charCodeAt(n) >= 53; // цифра «5» и выше
  const v = (BigInt(keep) + (up ? 1n : 0n)).toString().padStart(n + 1, "0");
  return { int: v.slice(0, v.length - n), frac: n ? v.slice(v.length - n) : "" };
}

export function formatDecimalString(s: string, lang: Lang, maxFrac?: number): string {
  const p = splitDecimal(s);
  if (!p) return s;
  let { int, frac } = p;
  if (maxFrac != null && frac.length > maxFrac) ({ int, frac } = roundDecimal(p, maxFrac));
  const sep = lang === "ru" ? NBSP : ",";
  const dec = lang === "ru" ? "," : ".";
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, sep);
  const isZero = /^0*$/.test(int) && /^0*$/.test(frac);
  return (p.neg && !isZero ? MINUS : "") + grouped + (frac ? dec + frac : "");
}
/** Число для таблицы: длинный хвост дроби («19 791,200751445087») округляется до сотых, у чисел меньше единицы — до трёх значащих цифр.
 *  До четырёх знаков показывается как есть. Точное значение остаётся в подсказке, паспорте, копировании и выгрузке. */
export function tidyDecimal(s: string, lang: Lang): string {
  const p = splitDecimal(s);
  if (!p || p.frac.length <= 4) return formatDecimalString(s, lang);
  const lead = /^0*/.exec(p.frac)![0].length;
  return formatDecimalString(s, lang, p.int === "0" && lead < p.frac.length ? Math.max(2, lead + 3) : 2);
}
const SUFFIX: Record<Lang, string[]> = {
  ru: ["", " тыс.", " млн", " млрд", " трлн"],
  en: ["", "K", "M", "B", "T"],
};

/** Сокращение «тыс., млн…» из десятичной строки: округление, а не отбрасывание; 999 950 даёт «1 млн». */
export function compactNumber(s: string | number, lang: Lang, digits = 1): string {
  const str = typeof s === "number" ? String(s) : s;
  const p = splitDecimal(str);
  if (!p) return str;
  let tier = Math.min(4, Math.floor((p.int.length - 1) / 3));
  if (tier === 0) return formatDecimalString(str, lang, digits);
  const shift = tier * 3;
  const cut = p.int.length - shift;
  let r = roundDecimal({ int: p.int.slice(0, cut), frac: p.int.slice(cut) + p.frac }, digits);
  if (r.int.length > 3 && tier < 4) { tier++; r = roundDecimal({ int: r.int.slice(0, r.int.length - 3), frac: r.int.slice(-3) + r.frac }, digits); }
  const tail = r.frac.replace(/0+$/, "");
  const dec = lang === "ru" ? "," : ".";
  const zero = /^0*$/.test(r.int) && !tail;
  return (p.neg && !zero ? MINUS : "") + r.int + (tail ? dec + tail : "") + SUFFIX[lang][tier];
}

export function isNumericType(t: ColumnType): boolean {
  return t === "integer" || t === "decimal" || t === "float";
}

export function formatCell(c: Cell, type: ColumnType, lang: Lang): string {
  if (c === null) return "";
  if (typeof c === "boolean") return c ? (lang === "ru" ? "да" : "yes") : lang === "ru" ? "нет" : "no";
  if (isNumericType(type)) {
    if (typeof c === "string") return formatDecimalString(c, lang);
    return formatDecimalString(String(c), lang);
  }
  if ((type === "date" || type === "datetime") && typeof c === "string") return formatDateValue(c, type, undefined, lang);
  return String(c);
}

/** Ячейка для показа: число без длинного хвоста дроби, остальное как в formatCell. */
export const tidyCell = (c: Cell, type: ColumnType, lang: Lang): string => (c != null && typeof c !== "boolean" && isNumericType(type) ? tidyDecimal(String(c), lang) : formatCell(c, type, lang));

const MONTHS_SHORT: Record<Lang, string[]> = {
  ru: ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"],
  en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
};
export const monthShort = (i: number, lang: Lang) => MONTHS_SHORT[lang][i] ?? "";

/** "2026-11-30" -> "30.11.2026" / "30 Nov 2026" (по-английски месяц словом: «02/01» читается двояко). Разбор по строке, без поясов. */
export function formatDate(iso: string, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return lang === "ru" ? `${m[3]}.${m[2]}.${m[1]}` : `${Number(m[3])} ${monthShort(Number(m[2]) - 1, "en")} ${m[1]}`;
}

/** Значение из результата: дата и время ровно как написаны в строке (служба сама отдала их в поясе расчёта). Без Date и без переводов по поясам. */
export function formatWritten(iso: string, lang: Lang): string {
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})/.exec(iso);
  if (!m) return formatDate(iso, lang);
  return `${formatDate(m[1]!, lang)} ${m[2]}:${m[3]}`;
}

/** Служебные отметки (посчитано, журнал) приходят в UTC (Z). Показываем в поясе проекта; без пояса — по местным часам. */
export function formatDateTime(iso: string, lang: Lang, tz?: string): string {
  if (/(Z|[+-]\d{2}:?\d{2})$/.test(iso)) {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      let parts: Record<string, string> = {};
      try {
        parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).formatToParts(d).map((x) => [x.type, x.value]));
      } catch { parts = {}; }
      if (parts.year) return `${formatDate(`${parts.year}-${parts.month}-${parts.day}`, lang)} ${parts.hour}:${parts.minute}`;
    }
  }
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})/.exec(iso);
  if (!m) return formatDate(iso, lang);
  return `${formatDate(m[1]!, lang)} ${m[2]}:${m[3]}`;
}

export function formatDuration(ms: number, lang: Lang): string {
  const dec = lang === "ru" ? "," : ".";
  if (ms < 1000) return `${ms} ${lang === "ru" ? "мс" : "ms"}`;
  const s = (ms / 1000).toFixed(1).replace(".", dec);
  return `${s} ${lang === "ru" ? "с" : "s"}`;
}

export function formatSeconds(sec: number | null, lang: Lang): string {
  if (sec == null) return "";
  const dec = lang === "ru" ? "," : ".";
  return `${sec.toFixed(1).replace(".", dec)} ${lang === "ru" ? "с" : "s"}`;
}

/** Деньги приходят строкой ("0.06"), показываем как есть, с двумя знаками. */
export function formatMoney(s: string, lang: Lang): string {
  const p = splitDecimal(s);
  if (!p) return s;
  const r = roundDecimal(p, 2);
  const text = formatDecimalString(`${r.int}.${r.frac.padEnd(2, "0")}`, lang);
  return lang === "ru" ? `${text} $` : text.replace(/^([-−]?)/, "$1$$");
}

/** Относительная дата для списка проектов. */
export function formatWhen(iso: string | null, lang: Lang, now = new Date()): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const day = (x: Date) => Math.floor(Date.UTC(x.getFullYear(), x.getMonth(), x.getDate()) / 86400000);
  const diff = day(now) - day(d);
  if (diff === 0) return lang === "ru" ? "сегодня" : "today";
  if (diff === 1) return lang === "ru" ? "вчера" : "yesterday";
  return formatDate(iso.slice(0, 10), lang);
}

export function plainPlural(lang: Lang, n: number): Intl.LDMLPluralRule {
  return new Intl.PluralRules(lang === "ru" ? "ru" : "en").select(n);
}

export function formatCount(n: number, lang: Lang): string {
  return formatDecimalString(String(Math.trunc(n)), lang);
}

/** Точная сумма десятичных строк (BigInt), без Number. Не числа пропускаются. */
export function sumDecimals(values: (string | number | null)[]): string {
  const parsed = values.map((v) => (v == null ? null : splitDecimal(String(v)))).filter((p): p is NonNullable<typeof p> => !!p);
  const scale = parsed.reduce((m, p) => Math.max(m, p.frac.length), 0);
  let total = 0n;
  for (const p of parsed) {
    const n = BigInt(p.int + p.frac.padEnd(scale, "0"));
    total += p.neg ? -n : n;
  }
  const neg = total < 0n;
  const digits = (neg ? -total : total).toString().padStart(scale + 1, "0");
  const int = digits.slice(0, digits.length - scale), frac = digits.slice(digits.length - scale);
  return `${neg ? "-" : ""}${int}${scale ? "." + frac : ""}`;
}

export type DateStep = "year" | "quarter" | "month" | "week" | "day";
const ROMAN = ["I", "II", "III", "IV"];

/**
 * Дата для показа. Шаг (год, квартал, месяц, неделя) берётся только из ResultColumn.dateStep: по значениям его не угадываем,
 * иначе обычная дата 1 января выглядела бы как «2025». Нет шага — полная дата; время показываем, если оно не полночь или колонка timestamp.
 */
export function formatDateValue(v: string, type: ColumnType | undefined, step: DateStep | undefined, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v);
  if (!m) return v;
  if (step === "year") return m[1]!;
  if (step === "quarter") { const q = Math.floor((Number(m[2]) - 1) / 3); return lang === "ru" ? `${ROMAN[q]} кв. ${m[1]}` : `Q${q + 1} ${m[1]}`; }
  if (step === "month") return `${monthShort(Number(m[2]) - 1, lang)} ${m[1]}`;
  if (step === "week") return `${lang === "ru" ? "неделя с" : "week of"} ${formatDate(v, lang)}`;
  if (step === "day") return formatDate(v, lang);
  const time = /[T ](\d{2}):(\d{2})/.exec(v);
  const midnight = !time || (time[1] === "00" && time[2] === "00");
  return type === "datetime" || !midnight ? formatWritten(v, lang) : formatDate(v, lang);
}

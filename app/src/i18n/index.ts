import { ru } from "./ru";
import { en } from "./en";
import type { Lang } from "../lib/format";
import { formatCount, plainPlural } from "../lib/format";
import type { RpcError } from "../api/types";

export type Plural = { one: string; few?: string; many?: string; other: string };
export type Entry = string | Plural;
export type Key = keyof typeof ru;
export type Dict = Record<Key, Entry>;

const dicts: Record<Lang, Dict> = { ru, en };
let current: Lang = "ru";

export function setLang(l: Lang): void {
  current = l;
  if (typeof document !== "undefined") document.documentElement.lang = l;
}
export const getLang = (): Lang => current;

function fill(s: string, params?: Record<string, string | number>): string {
  return params ? s.replace(/\{(\w+)\}/g, (m, k: string) => (k in params ? String(params[k]) : m)) : s;
}

const warned = new Set<string>();
/** Нет подписи: экран не падает, а показывает сам ключ. В разработке об этом один раз на ключ пишется в консоль. */
function missing(key: string): string {
  if (import.meta.env?.DEV && !warned.has(key)) { warned.add(key); console.warn(`[i18n] нет текста для ключа «${key}»`); }
  return key;
}
function entry(key: string): Entry | undefined {
  const d = dicts[current] as Record<string, Entry | undefined>;
  return d[key] ?? (ru as Record<string, Entry | undefined>)[key];
}

export function t(key: Key, params?: Record<string, string | number>): string {
  const e = entry(key);
  if (e === undefined || e === null) return missing(key);
  return fill(typeof e === "string" ? e : e.other, params);
}

/** Подпись типа колонки: известный `type.*`, иначе «Другое». Тип приходит от службы и может быть любым. */
export function typeLabel(type: string | undefined | null): string {
  const k = `type.${type ?? ""}`;
  return type && has(k) ? t(k as Key) : t("type.other");
}

/** Склонение по числу: ключ хранит формы one/few/many/other. */
export function tp(key: Key, n: number, params?: Record<string, string | number>): string {
  const e = entry(key);
  if (e === undefined || e === null) return missing(key);
  const shown = formatCount(n, current);
  if (typeof e === "string") return fill(e, { n: shown, ...params });
  const form = plainPlural(current, n);
  return fill(e[form as keyof Plural] ?? e.other, { n: shown, ...params });
}

/** Подпись параметра для человека: label из ядра, иначе перевод известного имени, иначе понятное слово по типу. Имя в SQL человеку не показываем. */
export function paramLabel(p: { name: string; label?: string; type?: string }): string {
  if (p.label) return p.label;
  const k = `param.${p.name}`;
  if (has(k)) return t(k as Key);
  if (p.type === "list") return t("param.named", { name: p.name }); // подписи нет: общие слова не отличают один список от другого, поэтому прямо говорим, что это имя параметра
  const byType = p.type ? `param.type.${p.type}` : "";
  return byType && has(byType) ? t(byType as Key) : p.name.replace(/_/g, " ");
}

export function has(key: string): key is Key {
  return key in ru;
}

/** Текст ошибки ядра: перевод по постоянному коду, иначе сообщение ядра. */
export function errorText(e: RpcError): { title: string; hint: string; detail: string } {
  const k = `err.${e.code}` as string;
  // перевод по коду, а точное сообщение ядра остаётся деталью: в нём место и причина
  if (has(k)) return { title: t(k), hint: has(`${k}.hint`) ? t(`${k}.hint` as Key) : e.hint ?? "", detail: [e.message, e.hint].filter((x) => x && x !== t(k)).join(" ") };
  return { title: e.message, hint: e.hint ?? "", detail: "" };
}

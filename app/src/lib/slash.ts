// Команды через «/»: подставляют понятный текст вопроса или открывают список. Скрытых действий нет.
import { type Key, t } from "../i18n";

export type SlashAct = "tables" | "file" | "model";
export interface Slash { id: string; name: string; hint: string; text?: string; act?: SlashAct }

const TEXTS = ["about", "compare", "why", "check"] as const;
export function slashList(dash: boolean): Slash[] {
  const say = (id: string): Slash => ({ id, name: t(`sl.${id}` as Key), hint: t(`sl.${id}.text` as Key), text: t(`sl.${id}.text` as Key) });
  const act = (id: SlashAct): Slash => ({ id, name: t(`sl.${id}` as Key), hint: t(`sl.${id}.hint` as Key), act: id });
  return [...(dash ? [say("build")] : TEXTS.map(say)), act("tables"), act("file"), act("model")];
}
/** Что набрано после «/» в начале поля; null — это не команда (дальше идёт текст или путь). */
export function slashAt(text: string): string | null {
  return /^\/[^\s/]*$/.test(text) ? text.slice(1) : null;
}
export function slashFind(list: Slash[], query: string): Slash[] {
  const q = query.toLowerCase();
  const by = (f: (s: Slash) => boolean) => list.filter(f);
  const first = by((s) => s.name.toLowerCase().startsWith(q) || s.id.startsWith(q));
  return [...first, ...by((s) => !first.includes(s) && q.length > 1 && s.hint.toLowerCase().includes(q))];
}

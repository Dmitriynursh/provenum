// Технический журнал со стороны окна: в службу уходит только класс ошибки и место в коде программы. Текст ошибки, значения и названия не уходят никогда.
import { call } from "../api/client";

export type ClientKind = "screen" | "promise" | "core";

/** Оставляет безопасные знаки: имя класса и места состоит из букв, цифр, точки, двоеточия, подчёркивания и дефиса. */
const safe = (s: string, max = 80): string => s.replace(/[^\w.:$@-]/g, "").slice(0, max) || "unknown";

/** Класс ошибки: имя класса, а не сообщение. Не ошибка (строка, число, объект) — просто «NonError». */
export function errorClass(e: unknown): string {
  if (e instanceof Error) return safe(e.constructor?.name && e.constructor.name !== "Object" ? e.constructor.name : e.name);
  return "NonError";
}

/** Место в программе: первая строка стека — имя функции и файл с номером строки, без пути и без адреса. Нет стека — unknown. */
export function errorPlace(e: unknown): string {
  const stack = e instanceof Error ? e.stack ?? "" : "";
  for (const line of stack.split("\n").slice(1)) {
    const m = /at\s+(?:async\s+)?(?:([\w$.<>]+)\s+\()?(?:.*[\\/])?([\w.-]+\.(?:tsx?|jsx?|mjs))(?:\?[^:)]*)?:(\d+)/.exec(line) ?? /^\s*([\w$.<>]*)@(?:.*[\\/])?([\w.-]+\.(?:tsx?|jsx?|mjs))(?:\?[^:)]*)?:(\d+)/.exec(line);
    if (m) return safe(`${m[1] ?? ""}@${m[2]}:${m[3]}`.replace(/^@/, ""));
  }
  return "unknown";
}

const seen = new Map<string, number>();
let total = 0;
/** Сообщает службе о падении окна. Одно и то же не чаще раза в 5 секунд, всего не больше 30 за запуск; сбой отправки ничего не ломает. */
export function reportClient(kind: ClientKind, name: string, where: string): void {
  const key = `${kind}|${name}|${where}`;
  const now = Date.now();
  if (total >= 30 || now - (seen.get(key) ?? 0) < 5000) return;
  seen.set(key, now); total++;
  send({ kind, name: safe(name, 60), where: safe(where, 100) });
}

type Msg = { kind: ClientKind; name: string; where: string };
const queue: Msg[] = [];
function send(m: Msg): void {
  // служба остановлена: отправлять некуда, запись ждёт перезапуска и уходит сразу после него
  try { void call("diag.client", m).catch(() => { if (queue.length < 10) queue.push(m); }); } catch { if (queue.length < 10) queue.push(m); }
}
/** После перезапуска службы: отправить то, что не ушло, пока она стояла. */
export function flushClientReports(): void { queue.splice(0).forEach(send); }

export function reportError(kind: ClientKind, e: unknown, where?: string): void {
  reportClient(kind, errorClass(e), where ?? errorPlace(e));
}

/** Необработанные ошибки окна и необработанные отказы обещаний. */
export function installClientDiag(): void {
  window.addEventListener("error", (ev) => reportError("screen", ev.error ?? ev.message));
  window.addEventListener("unhandledrejection", (ev) => reportError("promise", ev.reason));
}

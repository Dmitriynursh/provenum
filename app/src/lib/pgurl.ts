import type { PgConfig } from "../api/types";

export interface ParsedPg { pg: Partial<PgConfig>; password: string | null; shown: string }

const SSL: Record<string, PgConfig["ssl"]> = { disable: "disable", allow: "prefer", prefer: "prefer", require: "require", "verify-ca": "verify-full", "verify-full": "verify-full" };

/**
 * Разбор строки postgresql://пользователь:пароль@сервер:порт/база?sslmode=…
 * Пароль возвращается отдельно и в строку для показа не попадает: он нигде не сохраняется и не печатается.
 */
export function parsePgUrl(text: string): ParsedPg | null {
  const raw = text.trim();
  if (!/^postgres(ql)?:\/\//i.test(raw)) return null;
  let u: URL;
  try { u = new URL(raw); } catch { return null; }
  const dec = (s: string) => { try { return decodeURIComponent(s); } catch { return s; } };
  const host = u.hostname.replace(/^\[|\]$/g, "");
  const pg: Partial<PgConfig> = {};
  if (host) pg.host = dec(host);
  if (u.port) pg.port = Number(u.port);
  const db = dec(u.pathname.replace(/^\//, ""));
  if (db) pg.database = db;
  if (u.username) pg.user = dec(u.username);
  const mode = u.searchParams.get("sslmode");
  if (mode && SSL[mode.toLowerCase()]) pg.ssl = SSL[mode.toLowerCase()];
  const password = u.password ? dec(u.password) : null;
  const hostShown = host.includes(":") ? `[${host}]` : host;
  const shown = `postgresql://${u.username ? `${u.username}@` : ""}${hostShown}${u.port ? `:${u.port}` : ""}${u.pathname}${u.search}`;
  return { pg, password, shown };
}

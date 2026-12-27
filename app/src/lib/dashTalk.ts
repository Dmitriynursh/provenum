// Открыт ли разговор на дашборде. Выбор человека помнится; без выбора: открыт на широком экране при подключённой модели.
const KEY = "provenum.dashtalk";
export const WIDE = 1500;
export function startTalk(width: number, configured: boolean): boolean {
  let v: string | null = null;
  try { v = localStorage.getItem(KEY); } catch { /* хранилище недоступно */ }
  return configured && (v ? v === "1" : width >= WIDE);
}
export function rememberTalk(on: boolean): void { try { localStorage.setItem(KEY, on ? "1" : "0"); } catch { /* помним до закрытия экрана */ } }

// Исходные данные тестов и независимый расчёт ожидаемых чисел: разбор делается здесь, не службой и не окном.
import { writeFileSync } from "node:fs";

export interface SaleRow { date: string; region: string; amount: string }

// Число с запятой и пробелом-разделителем тысяч, как в файлах из Excel
export const SALES: SaleRow[] = [
  { date: "05.01.2025", region: "Север", amount: "1 250,50" }, { date: "17.01.2025", region: "Юг", amount: "980,25" },
  { date: "03.02.2025", region: "Север", amount: "1 410,00" }, { date: "21.02.2025", region: "Юг", amount: "760,75" },
  { date: "09.03.2025", region: "Север", amount: "1 120,10" }, { date: "28.03.2025", region: "Запад", amount: "2 305,05" },
  { date: "12.04.2025", region: "Юг", amount: "1 004,99" }, { date: "30.04.2025", region: "Запад", amount: "87,40" },
];

/** Сумма в копейках без плавающей точки: «1 250,50» → 125050. */
export function cents(text: string): number {
  const clean = text.replace(/[\s\u00a0\u202f]/g, "");
  const [int, frac = ""] = clean.split(",");
  return Number(int) * 100 + Number((frac + "00").slice(0, 2));
}

export function money(c: number): string {
  const s = String(c).padStart(3, "0");
  return `${s.slice(0, -2)},${s.slice(-2)}`;
}

export function totalsByRegion(rows: SaleRow[] = SALES): Record<string, number> {
  const out: Record<string, number> = {};
  for (const r of rows) out[r.region] = (out[r.region] ?? 0) + cents(r.amount);
  return out;
}

export const grandTotal = (rows: SaleRow[] = SALES): number => rows.reduce((a, r) => a + cents(r.amount), 0);

/** Файл с кодировкой utf-8 с BOM, разделителем «;», десятичной запятой и строкой «Итого» в конце. */
export function writeSalesCsv(path: string, rows: SaleRow[] = SALES): void {
  const lines = ["Дата;Регион;Сумма", ...rows.map((r) => `${r.date};${r.region};${r.amount}`), `Итого;;${money(grandTotal(rows)).replace(/\B(?=(\d{3})+,)/g, " ")}`];
  writeFileSync(path, "\ufeff" + lines.join("\r\n") + "\r\n", "utf8");
}

/** Число так, как его показывает окно: пробел между тысячами, запятая. Сравнивать после normalizeNumber. */
export const normalizeNumber = (s: string): string => s.replace(/[\s\u00a0\u202f]/g, "");

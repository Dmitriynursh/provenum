// Путь 4. Учебный проект с первого экрана: числа есть и совпадают с файлом (независимый расчёт по CSV проекта).
import { readFileSync } from "node:fs";
import { normalizeNumber } from "./data.ts";
import { expect, test } from "./fixtures.ts";

function csv(path: string): Record<string, string>[] {
  const [head, ...lines] = readFileSync(path, "utf8").replace(/^\ufeff/, "").trim().split(/\r?\n/);
  const cols = head!.split(",");
  return lines.map((l) => Object.fromEntries(l.split(",").map((v, i) => [cols[i]!, v])));
}

test("4. учебный проект: числа в анализе и на дашборде совпадают с файлом", async ({ app }) => {
  const { page } = app;
  await app.open();
  await page.getByRole("button", { name: /Учебный проект/ }).click();
  await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible({ timeout: 120_000 });

  // файлы и анализ грузятся заданием: ждём, как человек, пока уйдёт «Подождите…» и в списке появится анализ
  await expect(page.getByRole("navigation").getByRole("button", { name: "Прокат: первый анализ", exact: true })).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText("Подождите…")).toHaveCount(0);

  // независимый расчёт по файлам проекта; пути берём из последнего ответа службы о проекте
  const got = [...app.frames].reverse().find((f) => f.dir === "←" && f.json?.result?.demo === true && f.json.result.sources?.some((x: any) => x.file?.path))!;
  const files: string[] = got.json.result.sources.map((s: any) => s.file?.path).filter(Boolean);
  const rentalsPath = files.find((p) => p.endsWith("rentals.csv"));
  const stationsPath = files.find((p) => p.endsWith("stations.csv"));
  expect(rentalsPath, "в проекте есть файл поездок").toBeTruthy();
  const rows = csv(rentalsPath!).filter((r) => r.ride_date! >= "2024-04-01" && r.ride_date! < "2024-08-01");
  const amount = (r: Record<string, string>) => Number(r.amount);
  const all = { rides: rows.length, revenue: rows.reduce((a, r) => a + amount(r), 0) };
  const uniq = [...new Map(rows.map((r) => [r.rental_id, r])).values()];
  const dedup = { rides: uniq.length, revenue: uniq.reduce((a, r) => a + amount(r), 0) };
  const names = Object.fromEntries(csv(stationsPath!).map((s) => [s.station_code!, s.station_name!]));
  const byStation: Record<string, number> = {};
  for (const r of rows) byStation[names[r.station_code!]!] = (byStation[names[r.station_code!]!] ?? 0) + amount(r);

  // анализ: числа уже посчитаны
  await page.getByRole("navigation").getByRole("button", { name: "Прокат: первый анализ", exact: true }).click();
  const total = page.getByRole("region", { name: "Всего за период" }).getByRole("row").nth(1);
  await expect.poll(async () => normalizeNumber(await total.getByRole("cell").nth(0).innerText())).toBe(String(all.rides));
  await expect.poll(async () => normalizeNumber(await total.getByRole("cell").nth(1).innerText())).toBe(String(all.revenue));
  const uniqueRides = page.getByRole("region", { name: "Поездки без повторов" }).locator(".bigval"); // одно число показано числом
  await expect.poll(async () => normalizeNumber(await uniqueRides.innerText())).toBe(String(dedup.rides));
  expect(all.rides - dedup.rides, "в файле есть повторы, ради них учебный анализ").toBeGreaterThan(0);

  // дашборд: те же числа и выручка по станциям
  await page.getByRole("navigation").getByRole("button", { name: "Прокат за период", exact: true }).click();
  // одна строка из двух чисел показана крупно: каждое число — кнопка паспорта, подпись над ним
  const tile = page.locator(".tile.kpi"); // главные числа: каждое в своей плитке
  const big = async () => (await tile.allInnerTexts()).join("\n").split("\n").map((x) => normalizeNumber(x).toLowerCase()).filter(Boolean);
  for (const [label, want] of [["поездки", all.rides], ["выручка", all.revenue]] as const) {
    await expect.poll(async () => { const t = await big(); return t[t.indexOf(label) + 1]; }, { message: label }).toBe(String(want));
  }
  // выручка по месяцам (столбцы): суммы по файлу, независимый расчёт
  const list = page.getByRole("region", { name: "Выручка по месяцам (столбцы)" }).getByRole("list");
  const byMonth: Record<string, number> = {};
  for (const r of rows) byMonth[r.ride_date!.slice(0, 7)] = (byMonth[r.ride_date!.slice(0, 7)] ?? 0) + amount(r);
  for (const [ym, short] of [["2024-04", "апр"], ["2024-05", "май"], ["2024-06", "июн"], ["2024-07", "июл"]] as const) {
    const item = list.getByRole("listitem", { name: new RegExp(`^${short} 2024: `) });
    const label = (await item.getAttribute("aria-label"))!;
    expect(normalizeNumber(/: ([\d\s\u00a0\u202f]+)\./.exec(label)![1]!)).toBe(String(byMonth[ym]));
  }
});

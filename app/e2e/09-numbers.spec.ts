// Путь 9. Каждое число на плитке дашборда, в Начале и в тексте анализа совпадает с паспортом с точностью до округления; русский и английский.
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const SUF: [string, number][] = [[" трлн", 12], [" млрд", 9], [" млн", 6], [" тыс.", 3], ["T", 12], ["B", 9], ["M", 6], ["K", 3]];
/** Показанное число: значение, число знаков после запятой и множитель сокращения. */
function parse(text: string, lang: "ru" | "en"): { v: number; dec: number; mul: number } | null {
  let t = text.replace(/[\u2212]/g, "-").replace(/\u00a0/g, " ").trim();
  let mul = 1;
  for (const [s, p] of SUF) if (t.endsWith(s)) { t = t.slice(0, -s.length); mul = 10 ** p; }
  t = t.replace(/\s*(%|₸|\$|€|мин\.?|км|min|km)$/, "").trim();
  t = lang === "ru" ? t.replace(/ /g, "").replace(",", ".") : t.replace(/,/g, "");
  if (!/^-?\d+(\.\d+)?$/.test(t)) return null;
  return { v: Number(t) * mul, dec: (t.split(".")[1] ?? "").length, mul };
}
const close = (shown: { v: number; dec: number; mul: number }, exact: number) => Math.abs(shown.v - exact) <= 0.5 * 10 ** -shown.dec * shown.mul + Math.abs(exact) * 1e-12;

async function passportValue(page: Page, n: Locator, lang: "ru" | "en"): Promise<number | null> {
  await n.click();
  const p = page.getByRole("complementary").first();
  await p.locator(".big").waitFor();
  const full = p.locator("p.num");
  const text = (await full.count()) ? await full.first().innerText() : await p.locator(".big").innerText();
  return parse(text, lang)?.v ?? null;
}

for (const lang of ["ru", "en"] as const) {
  test(`9. числа сверху, в плитках и в тексте совпадают с паспортом (${lang})`, async ({ app }) => {
    test.setTimeout(420_000);
    const { page } = app;
    await app.open();
    if (lang === "en") {
      await page.getByRole("button", { name: "Настройки" }).click();
      await page.getByRole("button", { name: "English" }).click();
      await page.getByRole("button", { name: /To the project list/ }).click();
      await page.getByRole("button", { name: /^Sample project/ }).click();
    } else await page.getByRole("button", { name: /Учебный проект/ }).click();
    await page.locator("#side").waitFor({ timeout: 120_000 });
    const side0 = page.locator("#side");
    await expect.poll(async () => page.locator("#main .spin").count(), { timeout: 240_000 }).toBe(0);
    const dashBtn = side0.locator("h2").filter({ hasText: /Дашборды|Dashboards/ }).locator("+ .navrow > button");
    await expect(dashBtn).toBeVisible({ timeout: 240_000 });
    const exacts = { dash: [] as number[], an: [] as number[] };

    // дашборд: числа сверху и в плитках
    await dashBtn.click();
    const side = side0;
    await page.locator(".kp .n, .tile .n").first().waitFor({ timeout: 60_000 });
    const dashN = page.locator(".kp .n, .tile .n");
    const total = Math.min(await dashN.count(), 12);
    expect(total).toBeGreaterThan(2);
    for (let i = 0; i < total; i++) {
      const n = dashN.nth(i);
      const shown = parse((await n.innerText()).trim(), lang);
      if (!shown) continue;
      const exact = await passportValue(page, n, lang);
      if (exact === null) continue;
      exacts.dash.push(exact);
      expect(close(shown, exact), `дашборд ${lang}: показано ${shown.v}, паспорт ${exact}`).toBe(true);
    }
    // текст анализа
    await side.getByRole("button").filter({ hasText: lang === "ru" ? /Почему просел июнь/ : /Почему просел июнь|Why/ }).first().click();
    await page.locator(".lead .n").first().waitFor({ timeout: 60_000 });
    const leadN = page.locator(".lead .n");
    for (let i = 0; i < Math.min(await leadN.count(), 6); i++) {
      const n = leadN.nth(i);
      const shown = parse((await n.innerText()).trim(), lang);
      if (!shown) continue;
      const exact = await passportValue(page, n, lang);
      if (exact === null) continue;
      exacts.an.push(exact);
      expect(close(shown, exact), `текст анализа ${lang}: показано ${shown.v}, паспорт ${exact}`).toBe(true);
    }
    // Начало: главное число каждой строки совпадает с одним из чисел своего экрана до округления
    await side.getByRole("button").first().click();
    const rows = page.locator(".ar");
    await rows.first().waitFor();
    for (let i = 0; i < await rows.count(); i++) {
      const row = rows.nth(i);
      const shown = parse((await row.locator(".v").innerText()).trim(), lang);
      if (!shown) continue;
      const pool = [...exacts.dash, ...exacts.an];
      expect(pool.some((e) => close(shown, e)), `Начало ${lang}: ${shown.v} нет среди чисел экранов`).toBe(true);
    }
  });
}

// Путь 10. Учебный дашборд: последняя неделя неполная (данные по 29.07.2024, в неделе один день), под графиком об этом сказано; ru и en.
import { expect, test } from "./fixtures.ts";

for (const lang of ["ru", "en"] as const) {
  test(`10. неполная неделя помечена (${lang})`, async ({ app }) => {
    test.setTimeout(300_000);
    const { page } = app;
    await app.open();
    if (lang === "en") {
      await page.getByRole("button", { name: "Настройки" }).click();
      await page.getByRole("button", { name: "English" }).click();
      await page.getByRole("button", { name: /To the project list/ }).click();
      await page.getByRole("button", { name: /^Sample project/ }).click();
    } else await page.getByRole("button", { name: /Учебный проект/ }).click();
    const side = page.locator("#side");
    await side.waitFor({ timeout: 120_000 });
    await expect.poll(async () => page.locator("#main .spin").count(), { timeout: 240_000 }).toBe(0);
    const dashBtn = side.locator("h2").filter({ hasText: /Дашборды|Dashboards/ }).locator("+ .navrow > button");
    await expect(dashBtn).toBeVisible({ timeout: 240_000 });
    await dashBtn.click();
    const note = page.locator(".warnline").filter({ hasText: lang === "ru" ? /Неполная неделя с 29\.07\.2024: данные по 29\.07\.2024/ : /Incomplete week from 29 Jul 2024: data until 29 Jul 2024/ });
    await expect(note.first()).toBeVisible({ timeout: 60_000 });
  });
}

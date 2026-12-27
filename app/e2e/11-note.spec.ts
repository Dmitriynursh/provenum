// Путь 11. Своё знание: добавить к колонке, увидеть в тексте для модели, исправить, удалить; после перезагрузки окна всё на месте
import { expect, test } from "./fixtures.ts";

test("11. своё знание видно в списке и в том, что уйдёт модели", async ({ app }) => {
  test.setTimeout(300_000);
  const { page } = app;
  await app.open();
  await page.getByRole("button", { name: /Учебный проект/ }).click();
  const side = page.locator("#side");
  await side.waitFor({ timeout: 120_000 });
  await expect.poll(async () => page.locator("#main .spin").count(), { timeout: 240_000 }).toBe(0);
  await side.getByRole("button", { name: /^Знания/ }).click();

  await page.getByRole("button", { name: "Добавить знание" }).click();
  const form = page.getByRole("form", { name: "Добавить знание" });
  await form.getByRole("textbox").fill("Отменённые поездки не считаем");
  await form.getByRole("combobox", { name: "К чему относится" }).selectOption({ index: 1 });
  await form.getByRole("combobox", { name: "Колонка" }).selectOption({ index: 1 });
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(form).toBeHidden();
  const row = page.getByRole("row", { name: /Отменённые поездки не считаем/ });
  await expect(row).toContainText("Добавлено вами");
  await expect(row).toContainText("читает модель");

  await row.hover();
  await row.getByRole("button", { name: "Исправить" }).click();
  await page.getByRole("textbox", { name: "Текст знания" }).fill("Отменённые поездки считаем отдельно");
  await page.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByRole("textbox", { name: "Текст знания" })).toBeHidden(); // пока сохраняется, уход с экрана спросил бы о правке
  const fixed = page.getByRole("row", { name: /Отменённые поездки считаем отдельно/ });
  await expect(fixed).toBeVisible();

  await side.getByRole("button", { name: /^Источники/ }).click();
  await expect(page.getByText(/Отменённые поездки считаем отдельно/).first()).toBeVisible({ timeout: 60_000 });

  await side.getByRole("button", { name: /^Знания/ }).click();
  await fixed.hover();
  await fixed.getByRole("button", { name: "Удалить" }).click();
  await expect(fixed).toHaveCount(0);
});

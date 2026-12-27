// Путь 8. Шрифт Onest действительно подключён: и кириллица, и латиница рисуются им, а не запасным Segoe UI.
import { expect, test } from "./fixtures.ts";

test("8. шрифт Onest: проверка загрузки и ширины строки", async ({ app }) => {
  const { page } = app;
  await app.open();
  await page.getByRole("heading", { level: 1 }).first().waitFor();
  await page.evaluate(async () => { await document.fonts.load('400 13px "Onest Variable"', "Что посчитать"); await document.fonts.load('400 13px "Onest Variable"', "What to count"); await document.fonts.ready; });
  const r = await page.evaluate(() => {
    const w = (font: string, text: string) => { const c = document.createElement("canvas").getContext("2d")!; c.font = `400 40px ${font}`; return c.measureText(text).width; };
    const out: Record<string, unknown> = {
      loadedRu: document.fonts.check('400 13px "Onest Variable"', "Что посчитать?"),
      loadedEn: document.fonts.check('400 13px "Onest Variable"', "What to count?"),
      bodyFamily: getComputedStyle(document.body.firstElementChild!).fontFamily,
    };
    for (const [k, text] of [["ru", "Что посчитать? Проекты"], ["en", "What to count? Projects"]] as const) out[k] = [w('"Onest Variable", monospace', text), w("monospace", text), w('"Onest Variable", "Segoe UI"', text), w('"Segoe UI"', text)];
    return out;
  });
  expect(r.loadedRu).toBe(true);
  expect(r.loadedEn).toBe(true);
  expect(String(r.bodyFamily)).toContain("Onest Variable");
  // с запасным шрифтом строка была бы той же ширины, что и в одном лишь запасном: у Onest она другая
  for (const k of ["ru", "en"]) {
    const [onestMono, mono, onestSegoe, segoe] = r[k] as number[];
    expect(Math.abs(onestMono! - mono!), `${k}: Onest против monospace`).toBeGreaterThan(1);
    expect(Math.abs(onestSegoe! - segoe!), `${k}: Onest против Segoe UI`).toBeGreaterThan(1);
  }
});

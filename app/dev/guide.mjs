// Инструкция лежит внутри окна, чтобы открываться без сети: копируем docs/guide/<язык>.md и картинки в app/src/guide.
// Запуск: npm run guide (он же входит в npm run build). Копии лежат в репозитории, тест следит, чтобы они не отставали.
import { copyFileSync, existsSync, mkdirSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const from = join(here, "..", "..", "docs", "guide");
const to = join(here, "..", "src", "guide");
mkdirSync(to, { recursive: true });
for (const lang of ["ru", "en"]) {
  for (const f of [`${lang}.md`, `connect-postgres.${lang}.md`]) if (existsSync(join(from, f))) copyFileSync(join(from, f), join(to, f));
  const img = join(from, "img", lang);
  if (existsSync(img)) {
    mkdirSync(join(to, "img", lang), { recursive: true });
    for (const f of readdirSync(img)) if (/\.(png|jpe?g|svg)$/i.test(f)) copyFileSync(join(img, f), join(to, "img", lang, f));
  }
}
// скрипты для администратора базы: у того, кто поставил программу, репозитория нет
const sql = join(here, "..", "..", "scripts", "connect");
mkdirSync(join(to, "sql"), { recursive: true });
for (const f of readdirSync(sql)) if (f.endsWith(".sql")) copyFileSync(join(sql, f), join(to, "sql", f));
console.log("инструкция скопирована в app/src/guide");

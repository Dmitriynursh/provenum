// После прогона вычищаем пароль учебной базы из текстовых файлов результатов: при падении Playwright кладёт в error-context.md снимок страницы,
// а в нём может оказаться значение поля пароля. Каталог результатов лежит в .local (вне репозитория), но пароль не должен лежать и там.
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pgReader } from "./fixtures.ts";

function walk(dir: string, out: string[] = []): string[] {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) walk(p, out); else out.push(p);
  }
  return out;
}

export default function teardown(): void {
  const pg = pgReader();
  if (!pg?.password) return;
  const root = resolve(import.meta.dirname, "..", "..", ".local", "e2e", "results");
  try {
    for (const f of walk(root)) {
      if (!/\.(md|txt|json|log)$/i.test(f)) continue;
      const t = readFileSync(f, "utf8");
      if (t.includes(pg.password)) writeFileSync(f, t.split(pg.password).join("***"));
    }
  } catch { /* каталога результатов нет: ничего не падало */ }
}

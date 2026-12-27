// @ts-nocheck — читаем файлы как текст: типы Node окну не нужны, а CSS через ?raw в тестах приходит пустым
// Размер или цвет, названный в оформлении, но нигде не заданный, молча превращается в обычный: так однажды измельчало главное число паспорта.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const files = (dir) => readdirSync(dir, { withFileTypes: true }).flatMap((f) => (f.isDirectory() ? files(join(dir, f.name)) : /\.(css|tsx?)$/.test(f.name) && !/\.test\./.test(f.name) ? [join(dir, f.name)] : []));
const all = files("src").map((f) => readFileSync(f, "utf8")).join("\n");

describe("оформление", () => {
  it("каждая переменная, которую берут без запасного значения, где-то задана", () => {
    const used = new Set([...all.matchAll(/var\((--[a-z][\w-]*)\)/g)].map((m) => m[1]!));
    const set = new Set([...all.matchAll(/(--[a-z][\w-]*)["'`]?(?: as string)?\]?\s*[:,]/g)].map((m) => m[1]!));
    expect(used.size).toBeGreaterThan(20);
    expect([...used].filter((v) => !set.has(v))).toEqual([]);
  });
});

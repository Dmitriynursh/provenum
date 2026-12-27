// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
// @ts-ignore проверка читает файлы напрямую, типов node в окне нет
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";
import { Markdown, headings } from "./markdown";

afterEach(cleanup);
describe("инструкция внутри окна", () => {
  it("разбирает заголовки, списки, таблицы и код без HTML из текста", () => {
    const { container } = render(<Markdown text={"## Раздел\n\n1. Раз\n2. Два\n\n| a | b |\n|---|---|\n| 1 | <b>x</b> |\n\n```\nкод\n```\n\n[ссылка](https://example.com)"} />);
    expect(container.querySelector("h2")?.id).toBe("раздел");
    expect(container.querySelectorAll("ol li")).toHaveLength(2);
    expect(container.querySelectorAll("td")).toHaveLength(2);
    expect(container.querySelector("td b")).toBeNull(); // разметка из текста не исполняется
    expect(container.querySelector("a")).toBeNull(); // ссылка наружу кнопка, окно само никуда не переходит
  });
  it("копии инструкции в app/src/guide совпадают с docs/guide", () => {
    for (const l of ["ru", "en"]) {
      const a = readFileSync(`../docs/guide/${l}.md`, "utf8"), b = readFileSync(`src/guide/${l}.md`, "utf8");
      expect(b, `запустите npm run guide: ${l}`).toBe(a);
      expect(headings(a).length).toBeGreaterThan(3);
      const c = `connect-postgres.${l}.md`;
      expect(readFileSync(`src/guide/${c}`, "utf8"), `запустите npm run guide: ${c}`).toBe(readFileSync(`../docs/guide/${c}`, "utf8"));
      expect(a, "ссылка на инструкцию администратора открывается внутри программы").toContain(`](${c})`);
    }
    for (const f of ["create_role.sql", "check_role.sql", "drop_role.sql"])
      expect(readFileSync(`src/guide/sql/${f}`, "utf8"), `запустите npm run guide: ${f}`).toBe(readFileSync(`../scripts/connect/${f}`, "utf8"));
  });
});

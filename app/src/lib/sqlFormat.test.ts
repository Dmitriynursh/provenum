import { describe, expect, it } from "vitest";
import { formatSql, sqlChanged } from "./sqlFormat";
import { paramNames, withMissing } from "./params";

describe("форматирование SQL", () => {
  it("ключевые слова и переносы", () => {
    expect(formatSql("select a, sum(b) from t where x = 1 and y = 2 group by a")).toBe("SELECT a, sum(b)\nFROM t\nWHERE x = 1\n  AND y = 2\nGROUP BY a");
  });
  it("строки и параметры не трогает", () => {
    const s = formatSql("select 'from where' as f from t where d >= {{период.начало}}");
    expect(s).toContain("'from where'");
    expect(s).toContain("{{период.начало}}");
  });
});
describe("параметры", () => {
  it("имена без повторов", () => { expect(paramNames("a {{период.начало}} {{период.конец}} {{ филиал }}")).toEqual(["период", "филиал"]); });
  it("недостающие добавляются", () => { expect(withMissing("{{x}}", []).map((p) => p.name)).toEqual(["x"]); });
});

describe("запрос изменился", () => {
  it("пробелы по краям и пустое сохранённое не считаются изменением зря", () => {
    expect(sqlChanged("select 1  \n", "select 1")).toBe(false);
    expect(sqlChanged("select 1", "  select 1")).toBe(false);
    expect(sqlChanged("select 2", "select 1")).toBe(true);
    expect(sqlChanged("", undefined)).toBe(false);
    expect(sqlChanged("select 1", null)).toBe(true);
  });
});

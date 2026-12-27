import { describe, expect, it } from "vitest";
import { setLang } from "../i18n";
import { fmtValue, wordUnit } from "./kit";

describe("единицы", () => {
  it("слово-единицу не клеим к числу", () => {
    setLang("ru");
    expect(wordUnit("приёмов")).toBe("приёмов");
    expect(wordUnit("млн ₸")).toBeNull();
    expect(wordUnit("%")).toBeNull();
    expect(fmtValue("92", "приёмов").short).toBe("92");
    expect(fmtValue("92", "приёмов").full).toBe("92, приёмов");
    expect(fmtValue("212", "приёмов").short).toBe("212");
    expect(fmtValue("-46.7", "млн ₸").short).toBe("\u221246,7 млн ₸");
    expect(fmtValue("-2.6", "%").short).toBe("\u22122,6\u00a0%");
  });
});

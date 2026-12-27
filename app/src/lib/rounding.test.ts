import { describe, expect, it } from "vitest";
import { compactNumber, formatDecimalString, formatMoney } from "./format";

// Независимый эталон: всё в BigInt, масштаб 10^S.
const S = 12;
const scaled = (s: string): bigint => {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(s)!;
  const v = BigInt(m[2]! + (m[3] ?? "").padEnd(S, "0"));
  return m[1] ? -v : v;
};
/** Показанное число (оба языка) обратно в масштабное целое. */
const parse = (shown: string, lang: "ru" | "en"): { v: bigint; tier: number } => {
  let t = shown.replace("\u2212", "-").replace(/\u00a0/g, " ");
  let tier = 0;
  for (const [suf, k] of [[" трлн", 4], [" млрд", 3], [" млн", 2], [" тыс.", 1], ["T", 4], ["B", 3], ["M", 2], ["K", 1]] as const) if (t.endsWith(suf)) { t = t.slice(0, -suf.length); tier = k; }
  t = lang === "ru" ? t.replace(/ /g, "").replace(",", ".") : t.replace(/,/g, "");
  return { v: scaled(t), tier };
};
const rnd = (seed: number) => () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 2 ** 32;
const cases = (): string[] => {
  const r = rnd(7), out = ["0", "-0.04", "0.05", "999999.95", "999950", "1999999", "232683", "-999.5", "0.0000001", "9999999999999.99", "1147.9", "-1147.95", "999999999999999"];
  for (let i = 0; i < 4000; i++) {
    const il = 1 + Math.floor(r() * 15), fl = Math.floor(r() * 7);
    let int = ""; for (let k = 0; k < il; k++) int += Math.floor(r() * 10);
    let fr = ""; for (let k = 0; k < fl; k++) fr += Math.floor(r() * 10);
    out.push(`${r() < 0.3 ? "-" : ""}${int.replace(/^0+(?=\d)/, "")}${fr ? "." + fr : ""}`);
  }
  return out;
};

describe("округление чисел", () => {
  for (const lang of ["ru", "en"] as const) {
    it(`formatDecimalString: отличие не больше половины последнего знака (${lang})`, () => {
      for (const s of cases()) for (const n of [0, 1, 2, 3]) {
        const shown = formatDecimalString(s, lang, n);
        const { v } = parse(shown, lang);
        const half = 5n * 10n ** BigInt(S - n - 1);
        const d = v - scaled(s);
        expect(d <= half && -d <= half, `${s} -> ${shown} (n=${n})`).toBe(true);
        expect(shown.startsWith("\u2212") && /^\u22120([.,]0+)?$/.test(shown), `ноль без минуса: ${s} -> ${shown}`).toBe(false);
      }
    });
    it(`compactNumber: отличие не больше половины последнего знака (${lang})`, () => {
      for (const s of cases()) for (const digits of [1, 2]) {
        const shown = compactNumber(s, lang, digits);
        const { v, tier } = parse(shown, lang);
        const unit = 10n ** BigInt(3 * tier);
        const half = (5n * 10n ** BigInt(S - digits - 1)) * unit;
        const d = v * unit - scaled(s);
        expect(d <= half && -d <= half, `${s} -> ${shown}`).toBe(true);
      }
    });
  }
  it("известные случаи: половина от нуля и перенос разряда", () => {
    expect(compactNumber("999950", "ru")).toBe("1 млн");
    expect(compactNumber("999949", "ru")).toBe("999,9 тыс.");
    expect(compactNumber("1999999", "ru")).toBe("2 млн");
    expect(compactNumber("232683", "ru")).toBe("232,7 тыс.");
    expect(compactNumber("232683", "en")).toBe("232.7K");
    expect(compactNumber("-1999999", "en")).toBe("\u22122M");
    expect(formatDecimalString("1147.95", "en", 1)).toBe("1,148.0");
    expect(formatDecimalString("1147.9", "en", 2)).toBe("1,147.9");
    expect(formatDecimalString("-0.04", "ru", 1)).toBe("0,0");
    expect(formatDecimalString("2.5", "ru", 0)).toBe("3");
    expect(formatDecimalString("-2.5", "ru", 0)).toBe("\u22123");
    expect(formatMoney("0.005", "en")).toBe("$0.01");
  });
});

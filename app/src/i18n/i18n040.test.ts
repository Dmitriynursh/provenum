import { describe, expect, it } from "vitest";
import { ru } from "./ru";
import { en } from "./en";
import { CHART_TYPES, availability, typeAvailability } from "../lib/panelRules";
import { COLOR_KEYS } from "../lib/look";
import { PRESET_ORDER } from "../ui/ParamMenu";

const has = (k: string) => k in ru && k in (en as Record<string, unknown>);
describe("тексты 0.4.0: ключи, собираемые из значений, есть на обоих языках", () => {
  it("виды графиков, цвета, быстрые периоды, доли шага", () => {
    for (const t of CHART_TYPES) expect(has(`chart.${t}`), t).toBe(true);
    for (const k of COLOR_KEYS) expect(has(`ed.color.${k}`), k).toBe(true);
    for (const p of PRESET_ORDER) expect(has(`ed.preset.${p}`), p).toBe(true);
    for (const k of ["quarter", "month", "week", "day"]) expect(has(`ed.grain.${k}`), k).toBe(true);
    for (const k of ["good", "warn", "bad", "accent"]) expect(has(`ed.tone.${k}`), k).toBe(true);
    for (const k of ["query", "value_desc", "value_asc", "label"]) expect(has(`ed.sort.${k}`), k).toBe(true);
    for (const k of ["auto", "bottom", "right", "none"]) expect(has(`ed.legend.${k}`), k).toBe(true);
    for (const k of ["none", "last", "all"]) expect(has(`ed.labels.${k}`), k).toBe(true);
    for (const k of ["auto", "none", "thousand", "million", "billion"]) expect(has(`ed.scale.${k}`), k).toBe(true);
    for (const k of ["gt", "gte", "lt", "lte", "between"]) expect(has(`ed.rule.${k}`), k).toBe(true);
  });
  it("причины недоступного: каждая, которую выдают правила, переведена", () => {
    const cols = (names: [string, "text" | "decimal"][]) => names.map(([name, type]) => ({ name, type, unit: null, hidden: false }));
    const why = new Set<string>();
    for (const t of CHART_TYPES) { const a = typeAvailability(t, cols([["a", "text"]])); if (a.why) why.add(a.why); const b = typeAvailability(t, cols([["a", "decimal"]])); if (b.why) why.add(b.why); }
    for (const unit of [null, "₸", "%"]) for (const type of ["bar", "line", "pie", "waterfall"] as const) {
      const a = availability({ type, x: "a", y: ["b"] }, [{ name: "a", type: "date", unit: null, hidden: false }, { name: "b", type: "decimal", unit, hidden: false }]);
      for (const x of [a.sortable, a.canOther, a.horizontal, a.percent, a.unitEdit]) if (x.why) why.add(x.why);
    }
    expect(why.size).toBeGreaterThan(8);
    for (const w of why) expect(has(`ed.why.${w}`), w).toBe(true);
  });
});

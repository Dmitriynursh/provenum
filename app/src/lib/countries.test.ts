import { describe, expect, it } from "vitest";
import topo from "world-atlas/countries-110m.json";
import { COUNTRIES, findCountry, matchPlaces } from "./countries";

describe("страны", () => {
  it("находит по коду, русскому и английскому названию", () => {
    expect(findCountry("KZ")?.atlas).toBe("Kazakhstan");
    expect(findCountry("kaz")?.atlas).toBe("Kazakhstan");
    expect(findCountry("Казахстан")?.atlas).toBe("Kazakhstan");
    expect(findCountry("  россия ")?.iso2).toBe("RU");
    expect(findCountry("United States")?.iso3).toBe("USA");
    expect(findCountry("Кыргызстан")?.iso2).toBe("KG");
    expect(findCountry("Côte d'Ivoire")?.iso2).toBe("CI");
  });
  it("не узнанное — null, и перечисляется без повторов", () => {
    expect(findCountry("Атлантида")).toBeNull();
    const m = matchPlaces([{ place: "Атлантида", value: 1 }, { place: "KZ", value: 2 }, { place: "Атлантида", value: 3 }, { place: null, value: 4 }]);
    expect(m.found).toHaveLength(1);
    expect(m.unknown).toEqual(["Атлантида", "—"]);
  });
  it("все названия контуров из пакета есть в таблице, коды не повторяются", () => {
    const names = (topo as unknown as { objects: { countries: { geometries: { properties: { name: string } }[] } } }).objects.countries.geometries.map((g) => g.properties.name);
    const have = new Set(COUNTRIES.map((c) => c.atlas));
    const missing = names.filter((n) => !have.has(n));
    expect(missing).toEqual(["N. Cyprus", "Somaliland"]); // непризнанные: в таблице нет, перечисляются как нераспознанные
    expect(new Set(COUNTRIES.map((c) => c.iso2)).size).toBe(COUNTRIES.length);
    expect(new Set(COUNTRIES.map((c) => c.iso3)).size).toBe(COUNTRIES.length);
  });
});

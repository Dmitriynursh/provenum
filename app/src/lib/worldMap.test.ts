import { describe, expect, it } from "vitest";
import { fixGeometry, splitAntimeridian } from "./worldMap";

describe("карта: линия смены дат", () => {
  it("контур, пересекающий 180°, режется на два куска внутри карты", () => {
    const ring = [[170, 0], [-170, 0], [-170, 10], [170, 10], [170, 0]];
    const parts = splitAntimeridian(ring);
    expect(parts).toHaveLength(2);
    for (const p of parts) for (const [x] of p) { expect(x).toBeGreaterThanOrEqual(-180); expect(x).toBeLessThanOrEqual(180); }
    const spans = parts.map((p) => Math.max(...p.map((q) => q[0]!)) - Math.min(...p.map((q) => q[0]!)));
    expect(Math.max(...spans)).toBeLessThanOrEqual(10.0001); // полоса через весь мир не получается
  });
  it("обычный контур не трогаем", () => {
    const ring = [[10, 0], [20, 0], [20, 10], [10, 0]];
    expect(splitAntimeridian(ring)).toEqual([ring]);
  });
  it("Россия и Фиджи в данных пакета больше не тянутся через весь мир", async () => {
    const topo = (await import("world-atlas/countries-110m.json")).default as unknown as { objects: { countries: unknown } };
    const tc = await import("topojson-client");
    const fc = tc.feature(topo as never, topo.objects.countries as never) as unknown as { features: { properties: { name: string }; geometry: never }[] };
    for (const name of ["Russia", "Fiji"]) {
      const g = fixGeometry(fc.features.find((f) => f.properties.name === name)!.geometry);
      for (const poly of g.coordinates as number[][][][]) {
        const xs = poly[0]!.map((p) => p[0]!);
        expect(Math.max(...xs) - Math.min(...xs), name).toBeLessThan(180);
      }
    }
  });
});

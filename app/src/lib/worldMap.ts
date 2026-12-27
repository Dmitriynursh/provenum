// Контуры стран для вида «карта»: лежат внутри программы (пакет world-atlas, Natural Earth, общественное достояние),
// грузятся только когда нужна карта, без сети. Названия контуров совпадают с Country.atlas.
import * as echarts from "echarts/core";

type Ring = number[][];

/** Обрезка кольца вертикальной границей (Сазерленд — Ходжмен): оставляем часть, где долгота внутри [lo, hi]. */
function clipRing(ring: Ring, lo: number, hi: number): Ring {
  const side = (pts: Ring, inside: (x: number) => boolean, edge: number): Ring => {
    const out: Ring = [];
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i]!, b = pts[(i + 1) % pts.length]!;
      const ia = inside(a[0]!), ib = inside(b[0]!);
      const cut = (): number[] => { const k = (edge - a[0]!) / (b[0]! - a[0]!); return [edge, a[1]! + k * (b[1]! - a[1]!)]; };
      if (ia && ib) out.push(b);
      else if (ia && !ib) out.push(cut());
      else if (!ia && ib) { out.push(cut()); out.push(b); }
    }
    return out;
  };
  return side(side(ring, (x) => x >= lo, lo), (x) => x <= hi, hi);
}

/**
 * Контур, пересекающий линию смены дат (Россия, Фиджи), в плоской карте тянется полосой через весь мир.
 * Разворачиваем долготы подряд, режем на куски по ±180 и возвращаем каждый на своё место.
 */
export function splitAntimeridian(ring: Ring): Ring[] {
  let cross = false;
  for (let i = 1; i < ring.length; i++) if (Math.abs(ring[i]![0]! - ring[i - 1]![0]!) > 180) cross = true;
  if (!cross) return [ring];
  const un: Ring = [];
  let shift = 0;
  ring.forEach((p, i) => {
    if (i > 0) { const d = p[0]! - ring[i - 1]![0]!; if (d > 180) shift -= 360; else if (d < -180) shift += 360; }
    un.push([p[0]! + shift, p[1]!]);
  });
  const pieces: Ring[] = [];
  for (const [lo, hi, add] of [[-180, 180, 0], [180, 540, -360], [-540, -180, 360]] as const) {
    const part = clipRing(un, lo, hi).map((p) => [p[0]! + add, p[1]!]);
    if (part.length >= 3) pieces.push(part);
  }
  return pieces;
}

type Geometry = { type: "Polygon"; coordinates: Ring[] } | { type: "MultiPolygon"; coordinates: Ring[][] };
export function fixGeometry(g: Geometry): Geometry {
  const polys: Ring[][] = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
  const out: Ring[][] = [];
  for (const poly of polys) {
    const outer = splitAntimeridian(poly[0]!);
    if (outer.length === 1) { out.push([outer[0]!, ...poly.slice(1)]); continue; }
    for (const piece of outer) out.push([piece]); // у пересекающих линию контуров дыр в данных нет
  }
  return { type: "MultiPolygon", coordinates: out };
}

let loading: Promise<void> | null = null;

export function loadWorld(): Promise<void> {
  return (loading ??= (async () => {
    const [topo, tc] = await Promise.all([import("world-atlas/countries-110m.json"), import("topojson-client")]);
    const t = (topo as unknown as { default: never }).default ?? topo;
    const fc = tc.feature(t as never, (t as { objects: { countries: never } }).objects.countries) as unknown as { features: { properties: { name: string } }[] };
    const features = fc.features.filter((f) => f.properties.name !== "Antarctica").map((f) => ({ ...f, geometry: fixGeometry((f as unknown as { geometry: Geometry }).geometry), properties: { name: f.properties.name } }));
    echarts.registerMap("world", { type: "FeatureCollection", features } as never);
  })().catch((e) => { loading = null; throw e; }));
}

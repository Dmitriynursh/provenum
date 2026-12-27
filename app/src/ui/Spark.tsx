/** Мини-график: ряд по времени, последняя точка выделена. */
export function Spark({ values, w = 110, h = 22 }: { values: number[]; w?: number; h?: number }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values) * 0.97, hi = Math.max(...values), span = hi - lo || 1;
  const xy = values.map((v, i) => [3 + (i * (w - 6)) / (values.length - 1), h - 3 - ((v - lo) / span) * (h - 6)] as const);
  const e = xy[xy.length - 1]!;
  return (
    <svg width={w} height={h} aria-hidden="true" className="spk">
      <polyline points={xy.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ")} fill="none" stroke="var(--s1)" strokeWidth="1.5" strokeLinejoin="round" />
      <circle cx={e[0]} cy={e[1]} r="2.5" fill="var(--s1)" />
    </svg>
  );
}

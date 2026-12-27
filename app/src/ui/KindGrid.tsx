import { useId, useState } from "react";
import type { ChartType } from "../api/types";
import { t } from "../i18n";

const A = "var(--s1)", D = "var(--s2)", B = "var(--ink2)";
const r = (x: number, y: number, w: number, h: number, c = A) => <rect key={`${x}-${y}`} x={x} y={y} width={w} height={h} rx="1.5" fill={c} />;
const l = (d: string, c = A) => <path d={d} stroke={c} strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />;
const PIC: Record<ChartType, React.ReactNode> = {
  number: <text x="17" y="20" textAnchor="middle" fontSize="19" fontWeight="700" fill={A}>42</text>,
  bar: <>{r(3, 13, 6, 11)}{r(11, 8, 6, 16)}{r(19, 3, 6, 21)}{r(27, 10, 5, 14, D)}</>,
  line: l("M3 20l8-7 7 3 13-12"),
  area: <><path d="M3 19l8-7 7 3 13-11v20H3z" fill={A} opacity=".25" />{l("M3 19l8-7 7 3 13-11")}</>,
  stacked: <>{r(4, 14, 7, 10)}{r(4, 8, 7, 5, D)}{r(14, 11, 7, 13)}{r(14, 4, 7, 6, D)}{r(24, 9, 7, 15)}{r(24, 2, 7, 6, D)}</>,
  pie: <><circle cx="17" cy="13" r="8.5" stroke={D} strokeWidth="6" /><circle cx="17" cy="13" r="8.5" stroke={A} strokeWidth="6" strokeDasharray="32 60" transform="rotate(-90 17 13)" /></>,
  table: <>{r(3, 3, 28, 5)}{[11, 16, 21].map((y) => [r(3, y, 12, 2.5, D), r(20, y, 11, 2.5, D)])}</>,
  pivot: <>{r(3, 3, 8, 20)}{r(13, 3, 18, 5)}{[11, 18].map((y) => [r(13, y, 8, 5, D), r(23, y, 8, 5, D)])}</>,
  heat: <>{[3, 10, 17].map((y, i) => [3, 12, 21].map((x, k) => <rect key={`${x}${y}`} x={x} y={y} width="8" height="6" rx="1.5" fill={A} opacity={0.25 + (((i * 2 + k * 3) % 5) / 5) * 0.75} />))}</>,
  funnel: <>{r(3, 3, 28, 5)}{r(7, 10.5, 20, 5, D)}{r(12, 18, 10, 5, D)}</>,
  waterfall: <>{r(3, 12, 6, 12)}{r(11, 6, 6, 6, D)}{r(19, 6, 6, 5, B)}{r(27, 11, 5, 13)}</>,
  combo: <>{r(4, 14, 6, 10, D)}{r(14, 10, 6, 14, D)}{r(24, 12, 6, 12, D)}{l("M4 11l9-6 8 3 10-5")}</>,
  scatter: <>{[[7, 18], [12, 12], [18, 15], [22, 7], [28, 5]].map(([x, y]) => <circle key={x} cx={x} cy={y} r="2.6" fill={A} />)}</>,
  histogram: <>{r(3, 18, 5, 6)}{r(9, 12, 5, 12)}{r(15, 4, 5, 20)}{r(21, 9, 5, 15)}{r(27, 17, 5, 7)}</>,
  map: <><path d="M3 6l9-3 10 3 9-3v17l-9 3-10-3-9 3z" fill={D} /><circle cx="18" cy="12" r="4" fill={A} /></>,
};
/** Свои два цвета у каждого вида: главный и мягкий. Цвет только украшает, вид узнаётся по рисунку и подписи. */
const HUE: Record<ChartType, [string, string]> = {
  number: ["blue", "blue"], bar: ["blue", "pink"], line: ["violet", "violet"], area: ["cyan", "cyan"], stacked: ["blue", "orange"], pie: ["pink", "violet"], table: ["slate", "slate"], pivot: ["violet", "cyan"],
  heat: ["orange", "orange"], funnel: ["cyan", "blue"], waterfall: ["blue", "pink"], combo: ["orange", "blue"], scatter: ["pink", "pink"], histogram: ["cyan", "cyan"], map: ["pink", "cyan"],
};
const tint = (k: ChartType) => ({ "--s1": `var(--i-${HUE[k][0]})`, "--s2": `color-mix(in srgb,var(--i-${HUE[k][1]}) 50%,var(--up))` }) as React.CSSProperties;
export const KindIcon = ({ type }: { type: ChartType }) => <svg className="kic" style={tint(type)} width="34" height="26" viewBox="0 0 34 26" fill="none" aria-hidden="true">{PIC[type]}</svg>;

/** Выбор вида картинками. Недоступный вид виден бледным; причина — при наведении, фокусе и щелчке. */
export function KindGrid({ types, value, why, onPick }: { types: ChartType[]; value: ChartType; why: (k: ChartType) => string | null; onPick: (k: ChartType) => void }) {
  const [hint, setHint] = useState<ChartType | null>(null);
  const id = useId();
  const reason = hint && hint !== value ? why(hint) : null;
  return (
    <div>
      <div className="kinds" role="radiogroup" aria-label={t("chart.type")}>
        {types.map((k) => {
          const no = k === value ? null : why(k);
          return (
            <button key={k} type="button" role="radio" aria-checked={k === value} aria-disabled={no ? true : undefined} aria-describedby={no ? `${id}-w` : undefined} title={no ?? undefined}
              onMouseEnter={() => setHint(k)} onMouseLeave={() => setHint(null)} onFocus={() => setHint(k)} onBlur={() => setHint(null)}
              onClick={() => { if (no) setHint(k); else if (k !== value) onPick(k); }}>
              <KindIcon type={k} /><span>{t(`chart.${k}` as never)}</span>
            </button>
          );
        })}
      </div>
      <p className="kind-why" id={`${id}-w`} role="status">{reason ? `${t(`chart.${hint!}` as never)}: ${reason}` : ""}</p>
    </div>
  );
}

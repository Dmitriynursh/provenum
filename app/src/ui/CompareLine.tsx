import type { Comparison } from "../api/types";
import { getLang, t } from "../i18n";
import { formatDecimalString } from "../lib/format";
import { Icon } from "./kit";

/** Сравнение рядом с числом: разница, процент (если его можно считать), с чем сравнили, за сколько дней. Нельзя посчитать — причина готовой фразой. */
const minus = (s: string | null): string => (s ?? "").replace(/^-/, "\u2212");

export function CompareLine({ c, compact }: { c: Comparison; compact?: boolean }) {
  const lang = getLang();
  const up = c.delta != null ? Number(c.delta) > 0 : false, zero = c.delta != null && Number(c.delta) === 0;
  const pct = c.percent != null ? `${Number(c.percent) >= 0 ? "+" : "\u2212"}${formatDecimalString(String(Math.round(Math.abs(Number(c.percent)) * 10) / 10), lang)}\u00a0%` : null;
  if (c.reason && c.delta == null && c.base == null && !c.points) return <p className="cmp mut sm" role="note"><Icon n="info" /> {c.reason}</p>;
  if (compact) {
    // на плитке одна короткая строка: сначала то, что меняет смысл числа (неполные дни), полный текст — в подсказке
    const rest = [c.partialDays != null ? t("ed.cmp.partial", { n: c.partialDays }) : "", c.label, c.reason ?? ""].filter(Boolean);
    return (
      <p className="cmp c" role="note" title={[...rest, c.display ?? ""].filter(Boolean).join(". ")}>
        {c.delta != null && <b className={`num ${zero ? "" : up ? "up" : "dn"}`}>{zero ? "= " : up ? "▲ " : "▼ "}{pct ?? minus(c.deltaDisplay)}</b>}
        <span className="mut sm">{rest.join(" · ")}</span>
      </p>
    );
  }
  return (
    <p className="cmp" role="note">
      {c.delta != null && (
        <b className={`num ${zero ? "" : up ? "up" : "dn"}`} title={t("ed.cmp.exact", { base: c.display })}>{zero ? "= " : up ? "▲ " : "▼ "}{pct ?? minus(c.deltaDisplay)}{pct && c.deltaDisplay ? <span className="mut"> · {minus(c.deltaDisplay)}</span> : null}</b>
      )}
      <span className="mut sm"> {c.label}{c.display ? ` (${c.display})` : ""}</span>
      {c.partialDays != null && <span className="mut sm cmp-part">{t("ed.cmp.partial", { n: c.partialDays })}</span>}
      {c.reason && <span className="mut sm cmp-why">{c.reason}</span>}
    </p>
  );
}

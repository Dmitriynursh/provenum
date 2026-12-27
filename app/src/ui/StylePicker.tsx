import type { Settings } from "../api/types";
import { t } from "../i18n";
import { STYLES, type StyleId, chosenStyle, effectiveStyle, nextZoom } from "../lib/style";
import { setSettings } from "../store/actions";

/** Маленький дашборд в цветах стиля: data-style на самом рисунке берёт его переменные из styles.css. */
function Preview({ id }: { id: StyleId }) {
  const flat = id === "polosa", hero = id === "signal";
  const tile = (x: number, y: number, w: number, h: number, main = false) => (
    <g key={`${x}${y}`}><rect x={x} y={y} width={w} height={h} rx={flat ? 0 : 5} fill={main && hero ? "var(--s1)" : "var(--tile)"} />{flat && <rect x={x} y={y} width={w} height="1.5" fill="var(--ink)" />}</g>);
  return (
    <svg className="sty-p" data-style={id} viewBox="0 0 200 118" aria-hidden="true">
      <rect width="200" height="118" fill="var(--canvas)" />
      <rect x="10" y="9" width="46" height="7" rx="2" fill="var(--ink)" /><rect x="162" y="8" width="28" height="9" rx={flat ? 2 : 4} fill="var(--acc)" />
      {tile(10, 24, 112, 50, true)}{tile(128, 24, 62, 22)}{tile(128, 52, 62, 22)}{tile(10, 80, 86, 30)}{tile(102, 80, 88, 30)}
      <path d="M18 62l18-10 16 4 20-14 20 3 22-13" fill="none" stroke={hero ? "#fff" : "var(--s1)"} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
      <text x="134" y="40" fontSize="13" fontWeight={flat ? 400 : 700} fill="var(--ink)">9,1</text><text x="134" y="68" fontSize="13" fontWeight={flat ? 400 : 700} fill="var(--ink)">27%</text>
      {[44, 60, 30].map((w, i) => <rect key={w} x="18" y={87 + i * 7} width={w} height="4" rx="1" fill={i === 1 ? "var(--s1)" : "var(--s2)"} />)}
      {[12, 18, 9, 21, 15].map((h, i) => <rect key={i} x={112 + i * 15} y={106 - h} width="9" height={h} rx="1" fill={i === 3 ? "var(--s1)" : "var(--s2)"} />)}
    </svg>
  );
}

export function StylePicker({ settings }: { settings: Settings }) {
  const cur = chosenStyle(settings), follow = settings.followDark ?? settings.theme === "system";
  const now = effectiveStyle(settings);
  return (
    <div className="sty-w">
      <span className="lb" id="sty-l">{t("style.title")}</span>
      <div className="sty" role="radiogroup" aria-labelledby="sty-l">
        {STYLES.map((s) => (
          <button key={s} role="radio" aria-checked={s === now} onClick={() => void setSettings({ style: s, ...(s !== "night" && now === "night" ? { followDark: false } : {}) })}>
            <Preview id={s} /><b>{t(`style.${s}` as never)}</b><span className="mut sm">{t(`style.${s}.hint` as never)}</span>
          </button>
        ))}
      </div>
      <label className="chk1"><input type="checkbox" checked={follow} disabled={cur === "night"} onChange={(e) => void setSettings({ followDark: e.target.checked })} />{t("style.follow")}</label>
    </div>
  );
}

export function ZoomRow({ value }: { value: number }) {
  return (
    <div className="rw"><span>{t("zoom.title")}<br /><span className="mut sm">{t("zoom.hint")}</span></span>
      <span className="row"><button className="btn" aria-label={t("zoom.less")} disabled={nextZoom(value, -1) === value} onClick={() => void setSettings({ zoom: nextZoom(value, -1) })}>−</button>
        <b className="num" aria-live="polite" style={{ minWidth: 44, textAlign: "center" }}>{value} %</b>
        <button className="btn" aria-label={t("zoom.more")} disabled={nextZoom(value, 1) === value} onClick={() => void setSettings({ zoom: nextZoom(value, 1) })}>+</button></span></div>
  );
}

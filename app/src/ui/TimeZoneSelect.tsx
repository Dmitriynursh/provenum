import { useEffect, useMemo, useRef, useState } from "react";
import { getLang, t } from "../i18n";
import { Icon } from "./kit";

export const systemZone = (): string => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** Смещение пояса сейчас: «UTC+5», «UTC+5:30», «UTC». */
export function zoneOffset(zone: string, at = new Date()): string {
  try {
    const p = new Intl.DateTimeFormat("en", { timeZone: zone, timeZoneName: "shortOffset" }).formatToParts(at).find((x) => x.type === "timeZoneName")?.value ?? "";
    return p.replace("GMT", "UTC").replace(/^UTC[+-]0(:00)?$/, "UTC") || "UTC";
  } catch { return ""; }
}

const zoneName = (z: string) => z.replace(/_/g, " ");
const zoneNow = (z: string, lang: string) => { try { return new Intl.DateTimeFormat(lang, { timeZone: z, hour: "2-digit", minute: "2-digit" }).format(new Date()); } catch { return ""; } };

/** Выбор часового пояса одной строкой: показаны пояс, смещение и время сейчас; список с поиском по названию и смещению открывается под строкой. */
export function TimeZoneSelect({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [idx, setIdx] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const sys = systemZone();
  const lang = getLang();
  const all = useMemo(() => {
    const names = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? ["UTC", "Asia/Almaty", "Europe/Moscow"];
    const set = new Set([sys, ...names, value]);
    return [...set].map((z) => ({ z, off: zoneOffset(z) }));
  }, [sys, value]);
  const list = useMemo(() => {
    const n = q.trim().toLowerCase().replace(/\s+/g, " ");
    const hit = (x: { z: string; off: string }) => !n || x.z.toLowerCase().replace(/_/g, " ").includes(n) || x.off.toLowerCase().includes(n) || `${x.z} ${x.off}`.toLowerCase().includes(n);
    const city = (z: string) => z.split("/").pop()!.replace(/_/g, " ");
    const rest = all.filter((x) => x.z !== sys && x.z !== value && hit(x)).sort((a, b) => city(a.z).localeCompare(city(b.z), lang));
    const top = all.find((x) => x.z === sys && hit(x));
    const cur = all.find((x) => x.z === value && x.z !== sys && hit(x));
    return [...(top ? [top] : []), ...(cur ? [cur] : []), ...rest];
  }, [all, q, sys, value, lang]);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);
  const pick = (z: string) => { onChange(z); setOpen(false); setQ(""); (box.current?.querySelector("button") as HTMLElement | null)?.focus(); };
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); setOpen(false); }
    else if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(list.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); const x = list[idx]; if (x) pick(x.z); }
  };
  return (
    <div ref={box} style={{ position: "relative" }} onKeyDown={key}>
      <button id={id} type="button" className="tzbtn" aria-haspopup="listbox" aria-expanded={open} aria-label={`${t("tz.list")}: ${zoneName(value)}`} onClick={() => { setOpen(!open); setIdx(0); setTimeout(() => box.current?.querySelector("input")?.focus(), 0); }}>
        <span>{zoneName(value)}</span>
        <span className="mut">{zoneOffset(value)}, {t("tz.now", { time: zoneNow(value, lang) })}</span>
        <span className="grow" />
        <Icon n="sw" />
      </button>
      {open && (
        <div className="tzpop">
          <input className="inp" type="search" aria-label={t("tz.search")} placeholder={t("tz.search")} value={q} onChange={(e) => { setQ(e.target.value); setIdx(0); }} autoComplete="off" />
          <ul role="listbox" aria-label={t("tz.list")}>
            {list.slice(0, 200).map((x, i) => (
              <li key={x.z}><button type="button" role="option" aria-selected={i === idx || x.z === value} className={i === idx ? "on" : ""} onClick={() => pick(x.z)}><span className="grow">{zoneName(x.z)}{x.z === sys ? ` · ${t("tz.computer")}` : ""}</span><span className="mut">{x.off}</span></button></li>
            ))}
          </ul>
          {list.length === 0 && <p className="mut sm" style={{ padding: 8 }}>{t("tz.none")}</p>}
        </div>
      )}
    </div>
  );
}

import type { CSSProperties } from "react";
import type { Cell, ResultColumn, Tile } from "../api/types";
import { getLang, t } from "../i18n";
import { formatCell } from "../lib/format";
import { formatLook, goalInfo, ruleFor } from "../lib/look";
import { openPassport } from "../store/actions";
import { Dot, fmtValue } from "./kit";

/** Колонки крупного числа: у плитки со своим видом «Число» только выбранная, иначе все (так было и раньше). */
export function bigColumns(tile: Tile): { c: ResultColumn; k: number }[] {
  const all = (tile.result?.columns ?? []).map((c, k) => ({ c, k }));
  const own = tile.view && tile.chart.type === "number" ? all.filter((x) => tile.chart.y.includes(x.c.name)) : [];
  return own.length ? own : all;
}

/** Крупное число дашборда: формат, единица, правило раскраски и цель из вида плитки. Полное число — в подсказке, источник — по щелчку. */
export function BigValue({ tile, c, k, big }: { tile: Tile; c: ResultColumn; k: number; big?: boolean }) {
  const lang = getLang();
  const v: Cell = tile.preview[0]![k]!;
  const look = tile.chart.type === "number" ? tile.chart.look : undefined;
  const f = look?.format ? formatLook(v, c.unit, look.format, lang) : fmtValue(v, c.unit, formatCell(v, c.type, lang), 2);
  const mark = ruleFor(look?.rules, c.name, v);
  const g = goalInfo(look, v);
  const st = tile.stale && tile.state !== "blocked" ? "stale" : tile.state;
  const off = g?.deviation != null ? { up: !g.deviation.startsWith("-"), text: formatLook(g.deviation.replace("-", ""), c.unit, look?.format, lang).short } : null;
  return (
    <>
      <div className="v">
        <button className={`n ${big ? "bign " : ""}${st}`} style={{ "--len": Math.max(f.short.length, 4) } as CSSProperties} title={f.full} onClick={() => openPassport({ ref: tile.result!.ref, column: c.name, row: 0 })}>
          {mark && <span className={`rule ${mark.tone}`} role="img" aria-label={t(`ed.tone.${mark.tone}` as never)}>{mark.icon} </span>}{f.short}<Dot state={st} />
        </button>
        {f.unit && <span className="mut sm"> {f.unit}</span>}
      </div>
      {g && <p className="mut sm goalline">{t("ed.goal.line", { label: g.label || t("ed.goal.default"), value: formatLook(g.value, c.unit, look?.format, lang).short })}
        {off && <b className="num"> {off.up ? "▲ +" : "▼ −"}{off.text}</b>}</p>}
    </>
  );
}

import { Fragment, type ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { Cell, RpcError, State, ValueRef } from "../api/types";
import { errorText, getLang, t } from "../i18n";
import { compactNumber, formatDateTime, formatDecimalString, splitDecimal, tidyDecimal } from "../lib/format";
import { type PassTarget, getState, useStore } from "../store/store";
import { openPassport } from "../store/actions";

/** Все значки лежат в одной картинке-справочнике, как в макете. */
export function IconSprite() {
  return (
    <svg width="0" height="0" style={{ position: "absolute" }} aria-hidden="true">
      <defs>
        <symbol id="star" viewBox="0 0 16 16"><path d="M8 2.2l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 12l-3.8 2 .7-4.3-3.1-3 4.3-.6z" /></symbol>
        <symbol id="more" viewBox="0 0 16 16"><path d="M3.5 8h.01M8 8h.01M12.5 8h.01" strokeWidth="2.2" /></symbol>
        <symbol id="pl" viewBox="0 0 16 16"><path d="M2.5 3h11v10h-11zM6 3v10" /></symbol>
        <symbol id="pr" viewBox="0 0 16 16"><path d="M2.5 3h11v10h-11zM10 3v10" /></symbol>
        <symbol id="cal" viewBox="0 0 16 16"><path d="M2.5 4h11v9.5h-11zM2.5 7h11M5.5 2.5V5M10.5 2.5V5" /></symbol>
        <symbol id="chat" viewBox="0 0 16 16"><path d="M2.5 3h11v8H7l-3 2.5V11H2.5z" /></symbol>
        <symbol id="lock" viewBox="0 0 16 16"><path d="M4 7.5h8v6H4zM5.5 7.5V5a2.5 2.5 0 0 1 5 0v2.5" /></symbol>
        <symbol id="info" viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5" /><path d="M8 7.5V11M8 5.2h.01" /></symbol>
        <symbol id="coin" viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5" /><path d="M8 5v6M6.3 9.5c.8.9 3.4.8 3.4-.6 0-1.6-3.3-.8-3.3-2.2 0-1.2 2.3-1.4 3.1-.5" /></symbol>
        <symbol id="chk" viewBox="0 0 16 16"><path d="m3.5 8.5 3 3 6-7" /></symbol>
        <symbol id="spark" viewBox="0 0 16 16"><path d="M8 2v4M8 10v4M2 8h4M10 8h4" /></symbol>
        <symbol id="plus" viewBox="0 0 16 16"><path d="M8 3v10M3 8h10" /></symbol>
        <symbol id="home" viewBox="0 0 16 16"><path d="M2.5 7 8 2.5 13.5 7v6.5h-4v-4h-3v4h-4z" /></symbol>
        <symbol id="dash" viewBox="0 0 16 16"><rect x="2.5" y="2.5" width="4.5" height="6" rx="1" /><rect x="9" y="2.5" width="4.5" height="3.5" rx="1" /><rect x="2.5" y="10.5" width="4.5" height="3" rx="1" /><rect x="9" y="8" width="4.5" height="5.5" rx="1" /></symbol>
        <symbol id="db" viewBox="0 0 16 16"><ellipse cx="8" cy="4" rx="5" ry="2" /><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2" /></symbol>
        <symbol id="book" viewBox="0 0 16 16"><path d="M3 3.5A1.5 1.5 0 0 1 4.5 2H13v10H4.5A1.5 1.5 0 0 0 3 13.5zM3 13.5A.5.5 0 0 0 3.5 14H13" /></symbol>
        <symbol id="clock" viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.7" /><path d="M8 5v3.2l2 1.3" /></symbol>
        <symbol id="find" viewBox="0 0 16 16"><circle cx="7" cy="7" r="4.2" /><path d="m10.2 10.2 3.3 3.3" /></symbol>
        <symbol id="panel" viewBox="0 0 16 16"><rect x="2" y="3" width="12" height="10" rx="2" /><path d="M10 3v10" /></symbol>
        <symbol id="up" viewBox="0 0 16 16"><path d="M8 13V3M4 7l4-4 4 4" /></symbol>
        <symbol id="stop" viewBox="0 0 16 16"><rect x="4.5" y="4.5" width="7" height="7" rx="1" fill="currentColor" /></symbol>
        <symbol id="x" viewBox="0 0 16 16"><path d="m4 4 8 8M12 4l-8 8" /></symbol>
        <symbol id="moon" viewBox="0 0 16 16"><path d="M13 9.5A5.5 5.5 0 0 1 6.5 3 5.5 5.5 0 1 0 13 9.5z" /></symbol>
        <symbol id="sun" viewBox="0 0 16 16"><circle cx="8" cy="8" r="2.6" /><path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M3.6 12.4l1-1M11.4 4.6l1-1" /></symbol>
        <symbol id="clean" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" /><path d="m5.5 8.2 1.7 1.7 3.3-3.6" /></symbol>
        <symbol id="accepted" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" /><path d="M5.5 8.2 7.2 9.9l3.3-3.6M8 1.5v1.2" /></symbol>
        <symbol id="warning" viewBox="0 0 16 16"><path d="M8 2.2 14.3 13H1.7zM8 6.5v3M8 11.2v.1" /></symbol>
        <symbol id="not_checked" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" strokeDasharray="2.4 2.3" /></symbol>
        <symbol id="blocked" viewBox="0 0 16 16"><path d="M5.5 2h5L14 5.5v5L10.5 14h-5L2 10.5v-5zM5.5 8h5" /></symbol>
        <symbol id="stale" viewBox="0 0 16 16"><path d="M13 8a5 5 0 1 1-1.5-3.5M12 2v3H9" /></symbol>
        <symbol id="sw" viewBox="0 0 16 16"><path d="m5 6 3-3 3 3M5 10l3 3 3-3" /></symbol>
        <symbol id="run" viewBox="0 0 16 16"><path d="M8 2.2a5.8 5.8 0 1 1-5.8 5.8" /></symbol>
        <symbol id="file" viewBox="0 0 16 16"><path d="M4 2h5l3.5 3.5V14H4zM9 2v3.5h3.5" /></symbol>
        <symbol id="folder" viewBox="0 0 16 16"><path d="M2 4a1 1 0 0 1 1-1h3.500L8 4.700h5a1 1 0 0 1 1 1V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z" /></symbol>
        <symbol id="arr" viewBox="0 0 16 16"><path d="M3 3v5h9M9 5l3 3-3 3" /></symbol>
        <symbol id="eyeoff" viewBox="0 0 16 16"><path d="M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8zM2.5 13.5l11-11" /></symbol>
        <symbol id="eye" viewBox="0 0 16 16"><path d="M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8z" /><circle cx="8" cy="8" r="1.8" /></symbol>
        <symbol id="code" viewBox="0 0 16 16"><path d="M5.5 4.5 2 8l3.5 3.5M10.5 4.5 14 8l-3.5 3.5" /></symbol>
        <symbol id="down" viewBox="0 0 16 16"><path d="M8 2.5v8M4.5 7.5 8 11l3.5-3.5M3 13.5h10" /></symbol>
        <symbol id="gear" viewBox="0 0 16 16"><circle cx="8" cy="8" r="2" /><path d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1" /></symbol>
        <symbol id="undo" viewBox="0 0 16 16"><path d="M5 4 2.5 6.5 5 9M2.5 6.5H10a3.5 3.5 0 0 1 0 7H7" /></symbol>
        <symbol id="redo" viewBox="0 0 16 16"><path d="M11 4l2.5 2.5L11 9M13.5 6.5H6a3.5 3.5 0 0 0 0 7h3" /></symbol>
        <symbol id="trash" viewBox="0 0 16 16"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.5 8.5h6l.5-8.5" /></symbol>
        <symbol id="grip" viewBox="0 0 16 16"><path d="M6 4v.1M10 4v.1M6 8v.1M10 8v.1M6 12v.1M10 12v.1" strokeWidth="2" /></symbol>
        <symbol id="chev" viewBox="0 0 16 16"><path d="m6 4 4 4-4 4" /></symbol>
        <symbol id="edit" viewBox="0 0 16 16"><path d="M3 13l.5-3L11 2.5 13.5 5 6 12.5zM9.5 4l2.5 2.5" /></symbol>
        <symbol id="copy" viewBox="0 0 16 16"><rect x="5.5" y="5.5" width="7.5" height="8" rx="1.2" /><path d="M10.5 3.5v-.3A1.2 1.2 0 0 0 9.300 2H4.200A1.200 1.200 0 0 0 3 3.200V9.800A1.200 1.200 0 0 0 4.200 11H5.500" /></symbol>
        <symbol id="sortd" viewBox="0 0 16 16"><path d="M8 3v9M4.500 8.500 8 12l3.500-3.500" /></symbol>
        <symbol id="sorta" viewBox="0 0 16 16"><path d="M8 13V4M4.500 7.500 8 4l3.500 3.500" /></symbol>
        <symbol id="fs" viewBox="0 0 16 16"><path d="M2.500 6V2.500H6M10 2.500h3.500V6M13.500 10v3.500H10M6 13.500H2.500V10" /></symbol>
        <symbol id="fsx" viewBox="0 0 16 16"><path d="M6 2.500V6H2.500M13.500 6H10V2.500M10 13.500V10h3.500M2.500 10H6v3.500" /></symbol>
        <symbol id="filt" viewBox="0 0 16 16"><path d="M2 3.500h12L9.500 8.500V13l-3-1.500v-3z" /></symbol>
        <symbol id="rowsi" viewBox="0 0 16 16"><path d="M2.500 3.500h11v9h-11zM2.500 6.500h11M2.500 9.500h11M6.500 3.500v9" /></symbol>
        <symbol id="show" viewBox="0 0 16 16"><path d="M2.500 3h11v7.500h-11zM6 13.500h4M8 10.500v3" /></symbol>
        <symbol id="clip" viewBox="0 0 16 16"><path d="M12.500 7.500 7.800 12.200a2.700 2.700 0 0 1-3.800-3.800L9 3.400a1.800 1.800 0 0 1 2.500 2.500L6.700 10.700a.8.8 0 0 1-1.200-1.200L9.700 5.300" /></symbol>
        <symbol id="plug" viewBox="0 0 16 16"><path d="M6 2v3M10 2v3M4.500 5h7v2.500a3.500 3.500 0 0 1-7 0zM8 11v3" /></symbol>
        <symbol id="bell" viewBox="0 0 16 16"><path d="M4 11.500V7a4 4 0 0 1 8 0v4.500l1 .5H3zM6.800 13.800h2.400" /></symbol>
        <symbol id="keys" viewBox="0 0 16 16"><path d="M2 4.500h12v7H2zM4.500 7h.01M7 7h.01M9.500 7h.01M12 7h.01M5 9.500h6" /></symbol>
        <symbol id="min" viewBox="0 0 10 10"><path d="M0 5h10" /></symbol>
        <symbol id="max" viewBox="0 0 10 10"><path d="M.5.5h9v9h-9z" /></symbol>
        <symbol id="clo" viewBox="0 0 10 10"><path d="m0 0 10 10M10 0 0 10" /></symbol>
      </defs>
    </svg>
  );
}

export function Icon({ n, cls = "", size }: { n: string; cls?: string; size?: number }) {
  return (
    <svg className={`i ${cls}`} data-i={n} aria-hidden="true" style={size ? { width: size, height: size } : undefined}>
      <use href={`#${n}`} />
    </svg>
  );
}

/** «Не посчитано» только когда результата нет; есть результат и запрет — «Верить нельзя». */
export const stateLabel = (s: State | "stale", hasResult = false): string => (s === "blocked" && hasResult ? t("state.distrust") : t(`state.${s}` as never));

/** Форма точки: полная — проверено, половина — оговорка, пустая — не проверено или устарело, перечёркнутая — считать нельзя. Устаревшее никогда не выглядит проверенным. */
export const dotShape = (s: State | "stale"): "ok" | "warn" | "no" | "bad" | "acc" => (s === "clean" ? "ok" : s === "accepted" ? "acc" : s === "warning" ? "warn" : s === "blocked" ? "bad" : "no");

/** Точка источника с именем для чтеца экрана. label — своя подпись (например «Верить с оговоркой»). */
export function Dot({ state, label, hasResult = false }: { state: State | "stale"; label?: string; hasResult?: boolean }) {
  return <i className={`d ${dotShape(state)}`} role="img" aria-label={label ?? stateLabel(state, hasResult)} />;
}

/** Состояние точкой и словом: форма различается, а не только цвет. */
export function Chip({ state, hasResult = false }: { state: State | "stale"; hasResult?: boolean }) {
  return (
    <span className={`chip ${state}`}>
      <i className={`d ${dotShape(state)}`} aria-hidden="true" />
      {stateLabel(state, hasResult)}
    </span>
  );
}

/** Переключатель в виде тумблера. */
export function Toggle({ on, onChange, label, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} className="tg" onClick={() => onChange(!on)} />;
}

/** Меню «…» для редких действий: открывается кнопкой, закрывается Escape и щелчком снаружи, стрелки ходят по пунктам. */
export interface MenuItem { label: string; run: () => void; danger?: boolean; disabled?: boolean; sep?: boolean }
/** fixed — меню внутри прокручиваемого списка: место считается от окна, иначе край списка его обрежет. */
export function MoreMenu({ items, label, fixed }: { items: MenuItem[]; label?: string; fixed?: boolean }) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const toggle = () => {
    if (fixed && !open) {
      const r = box.current!.getBoundingClientRect(), h = items.length * 32 + 24;
      setAt({ left: Math.max(8, Math.min(r.left, innerWidth - 230)), top: r.bottom + 4 + h > innerHeight ? Math.max(8, r.top - h) : r.bottom + 4 });
    }
    setOpen(!open);
  };
  const box = useRef<HTMLSpanElement>(null);
  const [up, setUp] = useState(false); // под кнопкой не хватает места до края окна: меню открывается над ней
  useLayoutEffect(() => {
    if (!open || fixed) { setUp(false); return; }
    const b = box.current!.getBoundingClientRect(), h = box.current!.querySelector<HTMLElement>(":scope > .menu")?.offsetHeight ?? 0;
    setUp(b.bottom + 4 + h > innerHeight && b.top - 4 - h > 56); // 56: шапка окна
  }, [open, fixed]);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const gone = () => { if (fixed) setOpen(false); }; // список прокрутили: меню не остаётся висеть на прежнем месте
    document.addEventListener("mousedown", off);
    addEventListener("scroll", gone, true);
    addEventListener("resize", gone);
    setTimeout(() => box.current?.querySelector<HTMLElement>("[role=menuitem]:not(:disabled)")?.focus({ preventScroll: true }), 0);
    return () => { document.removeEventListener("mousedown", off); removeEventListener("scroll", gone, true); removeEventListener("resize", gone); };
  }, [open, fixed]);
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); setOpen(false); box.current?.querySelector<HTMLElement>("button")?.focus(); return; }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const its = [...(box.current?.querySelectorAll<HTMLElement>("[role=menuitem]:not(:disabled)") ?? [])];
    const i = its.indexOf(document.activeElement as HTMLElement);
    its[(i + (e.key === "ArrowDown" ? 1 : -1) + its.length) % its.length]?.focus();
  };
  return (
    <span className="mw" ref={box} onKeyDown={key}>
      <button className="ib" aria-haspopup="menu" aria-expanded={open} aria-label={label ?? t("common.more")} title={label ?? t("common.more")} onClick={toggle}><Icon n="more" /></button>
      {open && (
        <div className="menu" role="menu" style={fixed && at ? { position: "fixed", left: at.left, top: at.top, right: "auto", marginTop: 0 } : up ? { top: "auto", bottom: "100%", marginTop: 0, marginBottom: 4 } : undefined}>
          {items.map((x, i) => (
            <Fragment key={i}>
              {x.sep && <hr />}
              <button role="menuitem" className={x.danger ? "dng" : ""} disabled={x.disabled} onClick={() => { setOpen(false); x.run(); }}>{x.label}</button>
            </Fragment>
          ))}
        </div>
      )}
    </span>
  );
}

/** Запрет и «Устарело» вместе: показываем оба признака, запрет (и оговорка) первым и важнее. */
/** Причина «устарело» словами. */
export function StaleNote({ stale, reason }: { stale: boolean; reason?: "knowledge" | "changed" }) {
  if (!stale) return null;
  return <span className="mut sm">{t(reason === "knowledge" ? "stale.knowledge" : "stale.changed")}</span>;
}

export function StateChips({ state, stale, hasResult = false }: { state: State; stale: boolean; hasResult?: boolean }) {
  if (stale && (state === "blocked" || state === "warning")) {
    return <><Chip state={state} hasResult={hasResult} /><Chip state="stale" /></>;
  }
  return <Chip state={stale ? "stale" : state} hasResult={hasResult} />;
}

/**
 * Единица из данных приходит одним словом, склонять её за ядро нельзя («92 приёмов» неверно).
 * Знак (₸ $ € % …) и сокращение с ним («млн ₸») ставим рядом с числом. Единицу-слово («приёмов», «заявок») показываем отдельно:
 * в заголовке, подписи и подсказке «92, приёмов».
 */
export function wordUnit(unit: string | null | undefined): string | null {
  if (!unit || unit === "%") return null;
  return /[₸$€£¥₽°%]/.test(unit) ? null : unit;
}

/** Значение для показа: сокращённое и полное (полное строится из строки, без Number). */
export function fmtValue(value: Cell, unit: string | null | undefined, fallback = "", maxFrac?: number): { short: string; full: string; unit: string | null } {
  const lang = getLang();
  const word = wordUnit(unit);
  if (typeof value === "string" || typeof value === "number") {
    const s = String(value);
    if (splitDecimal(s)) {
      const u = unit && unit !== "%" && !word ? ` ${unit}` : "";
      const pc = unit === "%" ? "\u00a0%" : "";
      const compactable = !!unit && unit !== "%" && !/(^|\s)(млн|млрд|тыс|M|B|K)/i.test(unit);
      const full = formatDecimalString(s, lang) + pc + u;
      return { short: (compactable ? compactNumber(s, lang) : maxFrac == null ? tidyDecimal(s, lang) : formatDecimalString(s, lang, maxFrac)) + pc + u, full: word ? `${full}, ${word}` : full, unit: word };
    }
  }
  const text = value == null ? fallback : String(value);
  return { short: text || fallback, full: text || fallback, unit: null };
}

/** Значок вида источника: по расширению файла, одинаковый на всех экранах. */
export function SourceBadge({ source }: { source: { kind: string; file?: { path: string } | null } }) {
  const p = source.file?.path ?? "";
  const [cls, text] = source.kind !== "file" ? ["db", "PG"] : /\.xls[xm]?$/i.test(p) ? ["x", "XLS"] : /\.parquet$/i.test(p) ? ["c", "PQ"] : ["c", "CSV"];
  return <span aria-hidden="true" className={`ft ${cls}`}>{text}</span>;
}

/** Число с пунктиром, открывает паспорт. */
export function Num({ target, state = "clean", children, title }: { target: PassTarget; state?: State | "stale"; children: ReactNode; title?: string }) {
  const open = useStore((s) => s.passport);
  const on = !!open && open.ref === target.ref && open.column === target.column && JSON.stringify(open.key) === JSON.stringify(target.key) && open.row === target.row;
  return (
    <button className={`n ${state}`} aria-expanded={on} title={title ?? t("passport.open")} onClick={() => openPassport(target)}>
      {children}<Dot state={state} />
    </button>
  );
}

/** Число из ссылки ответа агента. */
export function RefNum({ r, suffix = "" }: { r: ValueRef; suffix?: string }) {
  const f = fmtValue(r.value ?? null, r.unit, r.display ?? "");
  const text = r.value != null ? f.short : r.display ?? "";
  return (
    <Num target={{ ref: r.result, column: r.column, key: r.key }} state={r.state ?? "clean"} title={r.value != null ? f.full : t("passport.open")}>
      {text}{suffix}
    </Num>
  );
}

const MARK = /\{\{(\w+)\}\}/g;
/** Текст с метками {{n1}}: числа берутся из ссылок, всё остальное остаётся текстом. */
export function RefText({ text, refs }: { text: string; refs?: Record<string, ValueRef> }) {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(MARK)) {
    // открывающая скобка или кавычка перед числом не остаётся одна в конце строки
    const before = text.slice(last, m.index), open = /[(«“"]$/.exec(before)?.[0] ?? "";
    out.push(<Named key={`t${m.index}`} text={open ? before.slice(0, -1) : before} />);
    const r = refs?.[m[1]!];
    // знак или единица сразу после числа («%», «₸», «мин») входят в число: строка не рвётся между ними
    const after = text.slice(m.index + m[0].length);
    const unit = r ? /^[\u00a0 ]?(%|₸|\$|€|₽|мин\.?|км|шт\.?|min|km)(?![\p{L}\d])/u.exec(after) : null;
    const node = r ? <RefNum key={m.index} r={r} suffix={unit && !(r?.unit ?? "").includes(unit[1]!) ? `${unit[1] === "%" && getLang() === "en" ? "" : "\u00a0"}${unit[1]}` : ""} /> : <span key={m.index} className="mut">{t("ref.missing")}</span>;
    out.push(open ? <span key={m.index} style={{ whiteSpace: "nowrap" }}>{open}{node}</span> : node);
    last = m.index + m[0].length + (unit ? unit[0].length : 0);
  }
  out.push(<Named key="end" text={text.slice(last)} />);
  return <>{out}</>;
}

/** Имена таблиц и колонок в обратных кавычках — моноширинным, без самих кавычек. */
export function Named({ text }: { text: string }) {
  if (!text.includes("`")) return <>{text}</>;
  return <>{text.split(/(`[^`\n]+`)/).map((x, i) => (i % 2 ? <code key={i} className="nm">{x.slice(1, -1)}</code> : x))}</>;
}

/** Черновик модели: на месте непроверенных чисел серые заглушки, самих чисел в нём нет. */
export function DraftText({ text }: { text: string }) {
  return <>{text.split("{{}}").map((x, i) => <span key={i}>{i > 0 && <span className="blank" role="img" aria-label={t("chat.blank")} title={t("chat.blank")} />}{x}</span>)}</>;
}

export function ErrorBox({ error, onRetry, retryLabel, children }: { error: RpcError; onRetry?: () => void; retryLabel?: string; children?: ReactNode }) {
  const e = errorText(error);
  return (
    <div className="err" role="alert">
      <b>{e.title}</b>
      {e.hint && <p className="sm">{e.hint}</p>}
      {e.detail && <p className="sm mut" style={{ overflowWrap: "anywhere" }}>{e.detail}</p>}
      {(onRetry || children) && (
        <p className="row wrap">
          {onRetry && <button className="btn" onClick={onRetry}>{retryLabel ?? t("common.retry")}</button>}
          {children}
        </p>
      )}
    </div>
  );
}

export function Empty({ title, text, children }: { title: string; text?: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <b>{title}</b>
      {text && <p className="mut">{text}</p>}
      {children && <div className="row wrap">{children}</div>}
    </div>
  );
}

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => <div key={i} className="sk" style={{ width: `${100 - i * 14}%` }} />)}
    </div>
  );
}

export function Seg<T extends string>({ value, options, onChange, label }: { value: T; options: { id: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <span className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.id} aria-pressed={value === o.id} onClick={() => onChange(o.id)}>{o.label}</button>
      ))}
    </span>
  );
}

export function Progress({ done, total }: { done: number; total: number | null }) {
  const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 40;
  return <div className="prog" role="progressbar" aria-valuenow={total ? pct : undefined} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${pct}%` }} /></div>;
}

/** Окно поверх страницы: фокус и Escape работают сами. */
export function Dialog({ title, onClose, children, footer, wide, bare, cls }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean; bare?: boolean; cls?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current!;
    const opener = document.activeElement as HTMLElement | null; // куда вернуть фокус после закрытия
    if (!d.open) d.showModal();
    return () => {
      d.close();
      // окно убирается из страницы вместе с закрытием, поэтому браузер сам фокус не возвращает
      setTimeout(() => { if (opener && document.contains(opener) && opener !== document.body) opener.focus({ preventScroll: true }); }, 0);
    };
  }, []);
  return (
    <dialog ref={ref} className={cls} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }} onClick={(e) => { if (e.target === ref.current) onClose(); }} style={wide ? { width: "min(760px,94vw)" } : undefined}>
      <div className={bare ? "sr" : "dh"} id={id}>{title}</div>
      <div className={bare ? "" : "db"}>{children}</div>
      {footer && <div className="df">{footer}</div>}
    </dialog>
  );
}

export function Field({ label, children, hint }: { label: string; children: (id: string) => ReactNode; hint?: string }) {
  const id = useId();
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      {children(id)}
      {hint && <small className="mut">{hint}</small>}
    </div>
  );
}

export function useProjectPath(): string {
  return getState().project?.path ?? "";
}

/** Время из ядра (UTC) в поясе открытого проекта. */
export const fmtTime = (iso: string): string => formatDateTime(iso, getLang(), getState().project?.timezone);

/** Стрелки в группе переключателей: переходят к соседнему варианту и выбирают его, как ждёт читатель экрана. */
export function radioKeys(e: React.KeyboardEvent<HTMLElement>): void {
  const k = e.key;
  if (!["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft", "Home", "End"].includes(k)) return;
  const radios = [...e.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]')];
  const cur = radios.findIndex((r) => r === document.activeElement);
  if (cur < 0) return;
  e.preventDefault();
  const next = k === "Home" ? 0 : k === "End" ? radios.length - 1 : (cur + (k === "ArrowDown" || k === "ArrowRight" ? 1 : -1) + radios.length) % radios.length;
  radios[next]!.focus();
  radios[next]!.click();
}

/** Через `ms` после начала долгой работы показывает пояснение: первый запуск готовит место для расчётов и может идти минуты. */
export function SlowNote({ ms = 3000 }: { ms?: number }) {
  const [late, setLate] = useState(false);
  useEffect(() => { const id = setTimeout(() => setLate(true), ms); return () => clearTimeout(id); }, [ms]);
  return late ? <p className="note not_checked" role="status"><Icon n="run" cls="spin" /><span>{t("slow.note")}</span></p> : null;
}

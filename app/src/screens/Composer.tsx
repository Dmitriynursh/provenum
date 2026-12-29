import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { AgentMode, TableCard, TableRef } from "../api/types";
import { t } from "../i18n";
import { useDirty } from "../lib/dirty";
import { mentionAt, sameRef } from "../lib/pick";
import { type Slash, slashAt, slashFind, slashList } from "../lib/slash";
import { go, toast } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { chooseFiles, composerOn } from "../ui/FileIntake";
import { Icon, Seg } from "../ui/kit";
import { ModelPick } from "../ui/ModelPick";
import { PickPanel, TableChips } from "../ui/TablePicker";

let lastMode: AgentMode = "work";
const kept = new Map<string, string>(); // недописанный текст полей с keep: переживает переход на вкладку и обратно

/**
 * Поле разговора: плашки выбранных таблиц, режим, «Данные», уровень отправки, отправка и остановка.
 * Enter отправляет, Shift+Enter переносит строку. Таблицы выбираются кнопкой «Данные» и через @ — это одно и то же состояние.
 * Пока агент работает (running), выбор общий для хода и не меняется: он показан из lockedTables.
 */
export function Composer({ id, rows = 2, placeholder, running, onSend, onStop, initial = "", tables, lockedTables, up, plain, keep, focus }: {
  id: string; rows?: number; placeholder: string; running?: boolean; onSend: (text: string, mode: AgentMode, tables: TableRef[]) => void | Promise<boolean>; onStop?: () => void; initial?: string;
  /** с какого выбора начинать (последний ход разговора) */
  tables?: TableRef[]; lockedTables?: TableRef[]; /** список открывается вверх (поле внизу панели) */ up?: boolean;
  /** без выбора режима (дашборд) */ plain?: boolean; /** помнить недописанное */ keep?: boolean; focus?: boolean;
}) {
  const [text, setText0] = useState(initial || (keep ? kept.get(id) ?? "" : ""));
  const setText = (v: string) => { if (keep) { if (v) kept.set(id, v); else kept.delete(id); } setText0(v); };
  const [mode, setMode] = useState<AgentMode>(lastMode);
  const [picked, setPicked] = useState<TableRef[]>(() => {
    const ask = id === "home" ? getState().ask : null;
    return ask ?? tables ?? [];
  });
  const [open, setOpen] = useState(false);
  const [activeId, setActiveId] = useState<string | undefined>();
  const [room, setRoom] = useState(400);
  const [mention, setMention] = useState<{ start: number; query: string } | null>(null);
  const [slash, setSlash] = useState<string | null>(null); // набранное после «/» в начале поля
  const [slashOn, setSlashOn] = useState(0);
  const [modelOpen, setModelOpen] = useState(false);
  const added = useStore((s) => (s.addPick?.to === id ? s.addPick : null));
  const ref = useRef<HTMLTextAreaElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const keys = useRef<((e: React.KeyboardEvent) => boolean) | null>(null);
  const uid = useId();
  useDirty(`composer:${id}`, t("close.dirty.composer"), text.trim() !== "");
  const level = useStore((s) => s.project?.sources[0]?.level ?? 2);
  const noSources = useStore((s) => (s.project?.sources.length ?? 0) === 0);
  const locked = !!running;
  const shown = locked ? lockedTables ?? picked : picked;
  // «Спросить» на экране «Источники»: выбор уже сделан, курсор в поле
  useEffect(() => {
    if (id === "home" && getState().ask) { set({ ask: null }); setTimeout(() => ref.current?.focus(), 0); } // после показа экрана: сразу курсор ещё не ставится
  }, [id]);
  useEffect(() => { if (focus) { const el = ref.current; el?.focus(); el?.setSelectionRange(el.value.length, el.value.length); } }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => composerOn(id), [id]);
  // файл, который добавили из этого поля: сразу выбран для вопроса
  useEffect(() => {
    if (!added) return;
    set({ addPick: null });
    const swap = picked.length > 0 && picked[0]!.source !== added.refs[0]?.source;
    if (added.refs.length) setPicked((cur) => (cur.length && cur[0]!.source === added.refs[0]!.source ? [...cur, ...added.refs.filter((r) => !cur.some((x) => sameRef(x, r)))] : added.refs));
    toast(t(swap ? "fi.swapped" : "fi.done"), "ok");
    setTimeout(() => ref.current?.focus(), 0);
  }, [added]); // eslint-disable-line react-hooks/exhaustive-deps
  // выбор общий для кнопки и @: список закрывается, когда агент начал работу
  useEffect(() => { if (locked) { setOpen(false); setMention(null); setSlash(null); } }, [locked]);
  // щелчок вне поля закрывает список
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { const el = e.target as HTMLElement; if (!wrap.current?.contains(el) && !el.closest("dialog")) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);

  const toggle = (card: TableCard) => {
    setPicked((cur) => {
      const r: TableRef = { source: card.source, name: card.name };
      if (cur.some((x) => sameRef(x, r))) return cur.filter((x) => !sameRef(x, r));
      if (cur.length && cur[0]!.source !== r.source) return cur; // таблицы другого источника не смешиваются
      return [...cur, r];
    });
  };
  const remove = (r: TableRef) => setPicked((cur) => cur.filter((x) => !sameRef(x, r)));
  /** Выбор через @: плашка добавляется, в тексте остаётся имя таблицы. */
  const pickMention = (card: TableCard) => {
    const m = mention;
    toggleOnly(card);
    if (m) {
      const el = ref.current;
      const caret = el?.selectionStart ?? text.length;
      const next = `${text.slice(0, m.start)}${card.name} ${text.slice(caret)}`;
      setText(next);
      const pos = m.start + card.name.length + 1;
      setTimeout(() => { el?.focus(); el?.setSelectionRange(pos, pos); }, 0);
    }
    setMention(null);
  };
  /** @ только добавляет таблицу: снять её тем же способом нельзя, она уже выбрана — остаётся. */
  const toggleOnly = (card: TableCard) => setPicked((cur) => {
    const r: TableRef = { source: card.source, name: card.name };
    if (cur.some((x) => sameRef(x, r)) || (cur.length && cur[0]!.source !== r.source)) return cur;
    return [...cur, r];
  });
  const send = () => {
    const v = text.trim();
    if (!v) return ref.current?.focus();
    const sent = onSend(v, mode, shown);
    setText("");
    if (sent) void sent.then((ok) => { if (!ok) setText0((cur) => { const back = cur || v; if (keep) kept.set(id, back); return back; }); }); // не ушло: текст возвращается в поле
    setMention(null);
  };
  const track = (el: HTMLTextAreaElement) => {
    if (locked) { setMention(null); setSlash(null); return; }
    const cmd = slashAt(el.value);
    if (cmd !== slash) { setSlash(cmd); setSlashOn(0); }
    setMention(mentionAt(el.value, el.selectionStart ?? el.value.length));
  };
  const closeList = () => { setOpen(false); btn.current?.focus(); };
  const mentionOpen = !!mention && !locked;
  const slashOpen = slash !== null && !locked;
  // сколько места под списком (или над ним): в низком окне список не уходит за край
  useEffect(() => {
    if (!open && !mentionOpen && !slashOpen) return;
    const calc = () => {
      const r = wrap.current?.getBoundingClientRect();
      if (!r) return;
      // край, за который список выходить не должен: панель или середина окна (они обрезают всё, что вылезло)
      const box = wrap.current?.closest("#right, #main")?.getBoundingClientRect();
      setRoom(Math.max(180, Math.floor(up ? r.top - (box?.top ?? 0) - 16 : (box?.bottom ?? innerHeight) - r.bottom - 16)));
    };
    calc();
    addEventListener("resize", calc);
    return () => removeEventListener("resize", calc);
  }, [open, mentionOpen, slashOpen, up]);
  const listId = `${uid}-pk`;
  const cmds = slash === null || locked ? [] : slashFind(slashList(!!plain), slash);
  const runSlash = (c: Slash) => {
    setSlash(null);
    setText(c.text ?? "");
    if (c.act === "tables" && !noSources) { setMention(null); setOpen(true); return; }
    if (c.act === "file") { void chooseFiles(id); return; }
    if (c.act === "model") { setModelOpen(true); return; }
    const el = ref.current, n = (c.text ?? "").length;
    setTimeout(() => { el?.focus(); el?.setSelectionRange(n, n); }, 0);
  };
  const key = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (slashOpen) {
      if (e.key === "Escape") { e.preventDefault(); setSlash(null); return; }
      if (cmds.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) { e.preventDefault(); setSlashOn((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + cmds.length) % cmds.length); return; }
      if (cmds.length && !e.nativeEvent.isComposing && ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab")) { e.preventDefault(); runSlash(cmds[slashOn] ?? cmds[0]!); return; }
    }
    if (mentionOpen && keys.current?.(e)) { e.preventDefault(); return; }
    if (e.key === "Escape" && mentionOpen) { e.preventDefault(); setMention(null); return; }
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
  };
  const dock = useMemo(() => (up ? "up" : "down"), [up]);
  return (
    <div className="comp" ref={wrap}>
      <TableChips tables={shown} onRemove={locked ? undefined : remove} readOnly={locked} />
      <textarea
        id={`q-${id}`} ref={ref} rows={rows} placeholder={placeholder} aria-label={t("composer.label")} value={text}
        {...(mentionOpen ? { role: "combobox", "aria-expanded": true, "aria-haspopup": "listbox", "aria-controls": listId, "aria-autocomplete": "list" as const, "aria-activedescendant": activeId } : slashOpen ? { role: "combobox", "aria-expanded": true, "aria-haspopup": "listbox", "aria-controls": listId, "aria-autocomplete": "list" as const, "aria-activedescendant": cmds.length ? `${listId}-${slashOn}` : undefined } : {})}
        onChange={(e) => { setText(e.target.value); track(e.target); }}
        onSelect={(e) => track(e.currentTarget)}
        onBlur={() => setTimeout(() => { if (document.activeElement !== ref.current) { setMention(null); setSlash(null); } }, 120)}
        onKeyDown={key}
      />
      <div className="row">
        {!plain && <Seg<AgentMode> label={t("composer.mode")} value={mode} onChange={(m) => { lastMode = m; setMode(m); }} options={[{ id: "ask", label: t("mode.ask") }, { id: "work", label: t("mode.work") }]} />}
        <button ref={btn} className="opt" type="button" aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? listId : undefined} disabled={locked || noSources}
          aria-label={shown.length ? `${t("pick.btn")}: ${shown.length}` : t("pick.btn")} title={locked ? t("pick.locked") : t("pick.btn.title")} onClick={() => { setMention(null); setOpen((v) => !v); }}>
          <Icon n="db" /><span className="lbl">{t("pick.btn")}</span>{shown.length > 0 && <b className="cnt" style={{ marginLeft: 2 }}>{shown.length}</b>}
        </button>
        <button className="opt" type="button" aria-label={t("fi.btn")} title={t("fi.btn.title")} disabled={locked} onClick={() => void chooseFiles(id)}><Icon n="clip" /></button>
        <button className="opt" aria-label={t(`level.${level}.short` as never)} title={t("composer.level.title")} onClick={() => go({ name: "sources" })}><Icon n="eye" /><span className="lbl">{t(`level.${level}.short` as never)}</span></button>
        <ModelPick open={modelOpen} setOpen={setModelOpen} up={up} running={running} onClosed={() => ref.current?.focus()} />
        {running && text.trim() === "" ? (
          <button className="go" aria-label={t("composer.stop")} title={t("composer.stop")} onClick={onStop}><Icon n="stop" /></button>
        ) : (
          <button className="go" aria-label={running ? t("composer.steer") : t("composer.send")} title={running ? t("composer.steer") : t("composer.send")} onClick={send}><Icon n="up" /></button>
        )}
      </div>
      {slashOpen && (
        <div className={`pkw ${dock}`}>
          <div className="slash" id={listId} role="listbox" aria-label={t("sl.title")} style={{ maxHeight: room }}>
            {cmds.map((c, i) => <button type="button" key={c.id} id={`${listId}-${i}`} role="option" aria-selected={i === slashOn} className={i === slashOn ? "on" : ""} tabIndex={-1} onMouseDown={(e) => e.preventDefault()} onMouseMove={() => setSlashOn(i)} onClick={() => runSlash(c)}><b>/{c.name}</b><span>{c.hint}</span></button>)}
            {cmds.length === 0 && <p className="mut sm">{t("sl.none")}</p>}
          </div>
        </div>
      )}
      {open && !locked && (
        <div className={`pkw ${dock}`} id={listId}>
          <PickPanel mode="button" room={room} picked={shown} onPick={toggle} onClose={closeList} onClear={() => setPicked([])} />
        </div>
      )}
      {mentionOpen && (
        <div className={`pkw ${dock}`} id={listId}>
          <PickPanel mode="mention" room={room} query={mention!.query} picked={shown} onPick={pickMention} onClose={() => setMention(null)} keys={keys} listLabel={t("pick.mention")} onActiveId={setActiveId} />
        </div>
      )}
    </div>
  );
}

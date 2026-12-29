// Какая модель ответит: видно у поля вопроса и меняется там же.
import { useEffect, useRef, useState } from "react";
import { call } from "../api/client";
import type { ModelConnection } from "../api/types";
import { type Key, has, t } from "../i18n";
import { go, handleError, setModel, toast } from "../store/actions";
import { useStore } from "../store/store";
import { Icon } from "./kit";

export const connName = (c: ModelConnection): string => c.name || t(`md.kind.${c.kind}` as Key);
export const missingWords = (list: string[]): string => list.map((x) => (has(`missing.${x}`) ? t(`missing.${x}` as Key) : x)).join(", ");

export function ModelPick({ open, setOpen, up, running, onClosed }: { open: boolean; setOpen: (v: boolean) => void; up?: boolean; running?: boolean; onClosed?: () => void }) {
  const m = useStore((s) => s.info?.model);
  const box = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const close = () => { setOpen(false); onClosed?.(); };
  useEffect(() => {
    if (!open) return;
    (box.current?.querySelector<HTMLElement>('[role=menuitemradio][aria-checked=true]') ?? box.current?.querySelector<HTMLElement>("[role^=menuitem]"))?.focus();
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as HTMLElement)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open, setOpen]);
  if (!m?.connections) return null;
  const pick = async (connection: string, model: string) => {
    close();
    if (m.active?.connection === connection && m.active.model === model) return;
    setBusy(true);
    try { setModel(await call("model.use", { connection, model })); toast(t("mp.set", { name: model }), "ok"); } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const list = [...box.current!.querySelectorAll<HTMLElement>("[role^=menuitem]:not([aria-disabled=true])")];
    list[(list.indexOf(document.activeElement as HTMLElement) + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length]?.focus();
  };
  return (
    <div className="mp" ref={box} onKeyDown={open ? keys : undefined}>
      <button type="button" className="mpb" disabled={busy} aria-haspopup="menu" aria-expanded={open} aria-label={t("mp.label", { name: m.model ?? "" })} title={running ? t("mp.running") : t("mp.title")} onClick={() => (open ? close() : setOpen(true))}>
        <Icon n="spark" /><span>{m.model}</span><Icon n="sw" />
      </button>
      {open && (
        <div className={`mpm ${up ? "up" : "down"}`} role="menu" aria-label={t("mp.title")}>
          {m.connections.map((c) => (
            <div key={c.id} role="group" aria-label={connName(c)}>
              <p className="mpg">{connName(c)}</p>
              {c.models.map((x) => {
                const on = m.active?.connection === c.id && m.active.model === x.id, no = x.missing.length > 0;
                return (
                  <button type="button" key={x.id} role="menuitemradio" aria-checked={on} aria-disabled={no || undefined} onClick={() => { if (!no) void pick(c.id, x.id); }}>
                    <span className="ck">{on && <Icon n="chk" />}</span><span className="grow">{x.id}{no && <small>{t("mp.need", { what: missingWords(x.missing) })}</small>}</span>
                  </button>
                );
              })}
            </div>
          ))}
          <button type="button" role="menuitem" className="mpset" onClick={() => { close(); go({ name: "settings" }); }}><span className="ck"><Icon n="gear" /></span>{t("mp.setup")}</button>
        </div>
      )}
    </div>
  );
}

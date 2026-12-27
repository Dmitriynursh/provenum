import { useEffect, useRef } from "react";
import { t } from "../i18n";

export interface PointAction { label: string; run: () => void; disabled?: boolean; hint?: string }

/** Меню у точки графика (правая кнопка) и то же самое для клавиатуры из меню плитки. Esc закрывает, фокус возвращается. */
export function PointMenu({ at, title, items, onClose }: { at: { x: number; y: number }; title: string; items: PointAction[]; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLElement | null>(null);
  useEffect(() => {
    back.current = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) onClose(); };
    document.addEventListener("mousedown", off);
    return () => { document.removeEventListener("mousedown", off); back.current?.focus?.(); };
  }, [onClose]);
  const x = Math.min(at.x, window.innerWidth - 250), y = Math.min(at.y, window.innerHeight - 40 - items.length * 32);
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); onClose(); return; }
    const bs = [...(box.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? [])];
    const i = bs.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "ArrowDown") { e.preventDefault(); bs[(i + 1) % bs.length]?.focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); bs[(i - 1 + bs.length) % bs.length]?.focus(); }
  };
  return (
    <div ref={box} className="menu ctxm" role="menu" aria-label={title} style={{ position: "fixed", left: x, top: y, zIndex: 50 }} onKeyDown={key}>
      <div className="ctx-t mut sm" title={title}>{title}</div>
      {items.map((a) => <button key={a.label} role="menuitem" disabled={a.disabled} title={a.hint} onClick={() => { onClose(); a.run(); }}>{a.label}</button>)}
      {items.length === 0 && <p className="mut sm" style={{ padding: 8 }}>{t("ed.menu.none")}</p>}
    </div>
  );
}

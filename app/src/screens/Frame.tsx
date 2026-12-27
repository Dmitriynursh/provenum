import { type CSSProperties, type ReactNode, useEffect, useState } from "react";
import { t } from "../i18n";
import { LIM, STEP, getPanels, hide, minMid, rWidth, resetWidth, resize, setStored, usePanels } from "../lib/panels";
import { set, useStore } from "../store/store";
import { Boundary } from "../ui/Boundary";
import { Icon } from "../ui/kit";
import { PassportPanel } from "./Passport";

const winWidth = () => document.getElementById("win")?.clientWidth || window.innerWidth;

/** Ручка за край панели: тянуть, двойной щелчок возвращает обычную ширину, стрелки двигают, до упора прячет. */
export function Grip({ side, rkey, rightShown, cls, off }: { side: "L" | "R"; rkey: string; rightShown: boolean; cls: string; off?: boolean }) {
  const p = usePanels();
  const cur = side === "L" ? p.L : rWidth(rkey);
  const label = side === "L" ? t("panel.left.width") : t("panel.right.width");
  const down = (e: React.PointerEvent<HTMLDivElement>) => {
    const g = e.currentTarget;
    g.setPointerCapture(e.pointerId);
    g.classList.add("on");
    document.body.classList.add("drag");
    const x0 = e.clientX, w0 = cur;
    g.onpointermove = (q) => { resize(side, rkey, w0 + (side === "L" ? 1 : -1) * (q.clientX - x0), winWidth(), rightShown); };
    g.onpointerup = g.onpointercancel = () => {
      g.onpointermove = null; g.onpointerup = null; g.onpointercancel = null;
      g.classList.remove("on");
      document.body.classList.remove("drag");
      const hiddenNow = side === "L" ? getPanels().hL : getPanels().hR;
      if (hiddenNow) setStored(side, rkey, w0); // спрятали, дотянув до упора: при возврате будет прежняя ширина
    };
  };
  const key = (e: React.KeyboardEvent) => {
    const d = ({ ArrowLeft: -STEP, ArrowRight: STEP } as Record<string, number | undefined>)[e.key];
    if (!d) return;
    e.preventDefault(); e.stopPropagation();
    resize(side, rkey, Math.max(LIM[side][0], cur + (side === "L" ? d : -d)), winWidth(), rightShown);
  };
  return (
    <div className={`grip ${cls}`} role="separator" aria-orientation="vertical" tabIndex={0} aria-label={label} aria-valuenow={cur} aria-valuemin={LIM[side][0]} aria-valuemax={LIM[side][1]}
      style={off ? { display: "none" } : undefined} title={t("panel.grip.hint")} onPointerDown={down} onDoubleClick={() => resetWidth(side, rkey)} onKeyDown={key} />
  );
}

/** Ширина окна программы: следим за ней, чтобы правая панель не вылезала в узком окне. */
function useWinWidth(): number {
  const [w, setW] = useState(winWidth());
  useEffect(() => {
    const el = document.getElementById("win");
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return w;
}

/** Экран с правой панелью. Панель занимает последний столбец: разговор, паспорт числа или то, что передал экран (aside). */
export function Frame({ head, cols = "minmax(0,1fr)", talk, aside, asideKey = "src", children }: {
  head: ReactNode; cols?: string; talk?: ReactNode; aside?: ReactNode; asideKey?: string; children: ReactNode;
}) {
  const passport = useStore((s) => s.passport);
  const p = usePanels();
  const kind = passport ? "passport" : talk ? "talk" : aside ? asideKey : null;
  const winW = useWinWidth();
  // в узком окне правая панель не помещается рядом с серединой: прячем её до тех пор, пока окно не расширят
  const avail = winW - (p.hL ? 0 : p.L) - minMid(kind);
  const shown = kind !== null && !p.hR && avail >= LIM.R[0];
  useEffect(() => { set({ rightKind: kind }); return () => set({ rightKind: null }); }, [kind]);
  const style = { gridTemplateColumns: `${cols}${shown ? " var(--rw)" : ""}`, ["--rw" as string]: `${kind ? Math.max(LIM.R[0], Math.min(rWidth(kind), avail)) : 340}px` } as CSSProperties;
  return (
    <>
      {head}
      <div className="cols" style={style}>
        {children}
        {shown && (passport || talk) && (
          <aside id="right" className="cp" aria-label={passport ? t("passport.title") : t("chat.title")}>
            <Boundary kind="panel" resetKey={passport ? `${passport.ref}|${passport.column}|${passport.row ?? ""}` : "talk"} onClose={passport ? () => set({ passport: null }) : () => hide("R")}>{passport ? <PassportPanel target={passport} /> : talk}</Boundary>
          </aside>
        )}
        {shown && !passport && !talk && aside && <aside id="right" aria-label={t("panel.right")}><Boundary kind="panel" resetKey={asideKey} onClose={() => hide("R")}>{aside}</Boundary></aside>}
        {kind && <Grip side="R" rkey={kind} rightShown={shown} cls="gr" off={!shown} />}
      </div>
    </>
  );
}

/** Закрыть правую панель крестиком. */
export function ClosePanelButton({ label }: { label?: string }) {
  return <button className="ib" aria-label={label ?? t("panel.hide")} title={label ?? t("panel.hide")} onClick={() => hide("R")}><Icon n="x" /></button>;
}

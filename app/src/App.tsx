import { applyStyle, effectiveStyle, nextZoom, toggledStyle } from "./lib/style";
import { createPortal } from "react-dom";
import { useEffect, useRef, useState } from "react";
import { closeNow, onCloseRequest } from "./api/client";
import { getLang, t } from "./i18n";
import { clearDirty } from "./lib/dirty";
import { analysisKey, saves } from "./lib/queue";
import { boot, closePassport, dismissToast, canCloseWindow, go, openProject, prepareClose, reconnectCore, redo, setSettings, undo } from "./store/actions";
import { type Route, getState, set, useStore } from "./store/store";
import { refit, toggle, usePanels } from "./lib/panels";
import { Dialog, Dot, ErrorBox, Icon, IconSprite, MoreMenu, Skeleton, stateLabel } from "./ui/kit";
import { showFolder } from "./api/client";
import { Mark } from "./ui/Mark";
import { Boundary } from "./ui/Boundary";
import { FileIntake } from "./ui/FileIntake";
import { Tabs, tabKeyDown } from "./ui/Tabs";
import { Grip } from "./screens/Frame";
import { Start } from "./screens/Start";
import { NewProject } from "./screens/NewProject";
import { Home } from "./screens/Home";
import { AnalysisScreen } from "./screens/Analysis";
import { Sources } from "./screens/Sources";
import { Knowledge } from "./screens/Knowledge";
import { DashboardScreen } from "./screens/Dashboard";
import { ExportScreen } from "./screens/Export";
import { Journal } from "./screens/Journal";
import { SettingsScreen } from "./screens/Settings";
import { Guide } from "./screens/Guide";
import { BuildFromTable } from "./screens/BuildDashboard";
import { NewDashboardDialog, useItemMenu } from "./ui/Items";

function WindowButtons() {
  const [max, setMax] = useState(false);
  const w = async () => (await import("@tauri-apps/api/window")).getCurrentWindow();
  useEffect(() => {
    let un: (() => void) | undefined;
    void (async () => {
      const win = await w();
      setMax(await win.isMaximized());
      un = await win.onResized(async () => setMax(await win.isMaximized()));
    })();
    return () => un?.();
  }, []);
  return (
    <span className="win">
      <button aria-label={t("win.minimize")} onClick={() => void w().then((x) => x.minimize())}><svg viewBox="0 0 10 10"><use href="#min" /></svg></button>
      <button aria-label={max ? t("win.restore") : t("win.maximize")} onClick={() => void w().then((x) => x.toggleMaximize())}><svg viewBox="0 0 10 10"><use href="#max" /></svg></button>
      <button className="cl" aria-label={t("win.close")} onClick={() => void w().then((x) => x.close())}><svg viewBox="0 0 10 10"><use href="#clo" /></svg></button>
    </span>
  );
}

/** Первый запуск на чистом компьютере долгий: через 2 секунды объясняем, что программа запускается. */
function BootNote() {
  const [late, setLate] = useState(false);
  useEffect(() => { const id = setTimeout(() => setLate(true), 2000); return () => clearTimeout(id); }, []);
  return late ? <p className="mut" role="status" style={{ marginTop: 16 }}>{t("boot.slow")}</p> : null;
}

function Header({ full }: { full: boolean }) {
  const project = useStore((s) => s.project);
  const rightKind = useStore((s) => s.rightKind);
  const tauri = useStore((s) => s.tauri);
  const settings = useStore((s) => s.info?.settings);
  const p = usePanels();
  const dark = effectiveStyle(settings) === "night";
  const toggleTheme = () => void setSettings(toggledStyle(settings));
  return (
    <header id="bar" data-tauri-drag-region onMouseDown={(e) => {
      // перетаскивание за верхнюю полосу и разворот по двойному щелчку; кнопки, поиск и поля не трогаем
      if (!tauri || e.button !== 0 || (e.target as HTMLElement).closest("button,input,a,select,kbd")) return;
      void import("@tauri-apps/api/window").then(({ getCurrentWindow }) => (e.detail === 2 ? getCurrentWindow().toggleMaximize() : getCurrentWindow().startDragging()));
    }}>
      <button className="skip" onClick={() => document.getElementById("main")?.focus()}>{t("skip.toContent")}</button>
      <span className="lh" data-tauri-drag-region>
        <span className="logo" data-tauri-drag-region><Mark cls="lg" />Provenum</span>
        {!full && <button className="ib" aria-pressed={!p.hL} aria-label={t("panel.left")} title={`${t("panel.left")}, Ctrl+B`} onClick={() => toggle("L")}><Icon n="pl" /></button>}
      </span>
      {!full && project && (
        <span className="crumb">
          <button title={t("nav.switch")} aria-label={`${project.name}. ${t("nav.switch")}`} onClick={() => go({ name: "start" })}><b>{project.name}</b><Icon n="sw" /></button>
          <MoreMenu label={`${t("common.more")}: ${project.name}`} items={[{ label: t("nav.showFolder"), run: () => void showFolder(project.path) }, { label: t("nav.guide"), run: () => go({ name: "guide" }) }]} />
        </span>
      )}
      {!full && project ? <Tabs key={project.path} /> : null}
      <span className="grow" data-tauri-drag-region />
      <button className="find" onClick={() => set({ cmd: true })} aria-label={t("cmd.open")}><Icon n="find" /><span>{t("cmd.find")}</span><kbd>Ctrl K</kbd></button>
      <button className="ib" aria-label={t("theme.toggle")} title={t("theme.toggle")} onClick={toggleTheme}><Icon n={dark ? "sun" : "moon"} /></button>
      {rightKind && <button className="ib" aria-pressed={!p.hR} aria-label={t("panel.right")} title={`${t("panel.right")}, Ctrl+Alt+B`} onClick={() => toggle("R")}><Icon n="pr" /></button>}
      {tauri && <WindowButtons />}
    </header>
  );
}

function NavBtn({ route, icon, label, cls = "", extra, current }: { route: Route; icon: string; label: string; cls?: string; extra?: React.ReactNode; current: boolean }) {
  return (
    <button title={label} aria-label={label} aria-current={current ? "page" : undefined} onClick={() => go(route)}>
      <Icon n={icon} cls={cls} />
      <span>{label}</span>
      {extra}
    </button>
  );
}

function Side() {
  const route = useStore((s) => s.route);
  const project = useStore((s) => s.project)!;
  const rn = route.name;
  const [build, setBuild] = useState(false);
  const [fresh, setFresh] = useState(false);
  const menu = useItemMenu();
  return (
    <nav id="side" aria-label={t("nav.project")}>
      {/* список прокручивается сам, «Настройки» закреплены внизу и не уходят за край при длинном списке анализов */}
      <div className="sidelist">
      <NavBtn route={{ name: "home" }} icon="home" label={t("nav.home")} current={rn === "home"} />
      <button title={t("nav.newQuestion")} aria-label={t("nav.newQuestion")} className="new" onClick={() => go({ name: "home" })}><Icon n="plus" /><span>{t("nav.newQuestion")}</span><kbd>Ctrl N</kbd></button>
      <h2>{t("nav.analyses")}</h2>
      {!project.analyses.some((a) => !a.forDashboard) && <p className="mut sm navnote">{t("nav.noAnalyses")}</p>}
      {project.analyses.filter((a) => !a.forDashboard).map((a) => (
        <div key={a.id} className="navrow">
          <button title={a.title} aria-label={a.title} aria-current={rn === "analysis" && route.id === a.id ? "page" : undefined} onClick={() => go({ name: "analysis", id: a.id })}>
            <Dot state={a.stale ? "stale" : a.state} /><span>{a.title}</span>
          </button>
          <MoreMenu fixed label={t("item.actions", { name: a.title })} items={menu.items({ kind: "analysis", id: a.id, title: a.title })} />
        </div>
      ))}
      <h2>{t("nav.dashboards")}</h2>
      {project.dashboards.map((d) => (
        <div key={d.id} className="navrow">
          <NavBtn route={{ name: "dashboard", id: d.id }} icon="dash" label={d.title} current={rn === "dashboard" && route.id === d.id} />
          <MoreMenu fixed label={t("item.actions", { name: d.title })} items={menu.items({ kind: "dashboard", id: d.id, title: d.title })} />
        </div>
      ))}
      <button className="addb" title={t("item.newDash.hint")} aria-label={t("item.newDash")} onClick={() => setFresh(true)}><Icon n="plus" /><span>{t("item.newDash")}</span></button>
      <button className="addb" title={t("build.entry.hint")} aria-label={t("build.entry")} onClick={() => setBuild(true)}><Icon n="plus" /><span>{t("build.entry")}</span></button>
      <h2>{t("nav.project")}</h2>
      <NavBtn route={{ name: "sources" }} icon="db" label={t("nav.sources")} current={rn === "sources"} />
      <NavBtn route={{ name: "knowledge" }} icon="book" label={t("nav.knowledge")} current={rn === "knowledge"}
        extra={project.questions > 0 ? <b className="cnt" title={t("nav.questionsWaiting", { n: project.questions })}>{project.questions}</b> : null} />
      <NavBtn route={{ name: "journal" }} icon="clock" label={t("nav.journal")} current={rn === "journal"} />
      </div>
      <div className="sidefoot">
        <NavBtn route={{ name: "settings" }} icon="gear" label={t("nav.settings")} current={rn === "settings"} />
      </div>
      {/* окна живут вне списка: иначе на них действуют стили кнопок списка */}
      {createPortal(<>{build && <BuildFromTable onClose={() => setBuild(false)} />}{fresh && <NewDashboardDialog onClose={() => setFresh(false)} />}{menu.dialogs}</>, document.getElementById("win") ?? document.body)}
    </nav>
  );
}

/** Ключ экрана: при переходе на другой экран защита от падения снимается. */
export const routeKey = (r: Route): string => `${r.name}:${"id" in r ? r.id : ""}:${"nonce" in r ? r.nonce ?? 0 : 0}`;

function Main() {
  const route = useStore((s) => s.route);
  switch (route.name) {
    case "start": return <Start />;
    case "new": return <NewProject key={route.nonce ?? 0} into={route.into} startStage={route.stage} />;
    case "home": return <Home />;
    case "analysis": return <AnalysisScreen id={route.id} step={route.step} tab={route.tab} />;
    case "sources": return <Sources />;
    case "knowledge": return <Knowledge />;
    case "dashboard": return <DashboardScreen id={route.id} />;
    case "journal": return <Journal />;
    case "export": return <ExportScreen what={route.what} />;
    case "settings": return <SettingsScreen />;
    case "guide": return <Guide />;
  }
}

function Palette() {
  const open = useStore((s) => s.cmd);
  const project = useStore((s) => s.project);
  const info = useStore((s) => s.info);
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const inp = useRef<HTMLInputElement>(null);
  const items: { label: string; icon: string; run: () => void }[] = [];
  if (project) {
    items.push({ label: t("nav.newQuestion"), icon: "plus", run: () => go({ name: "home" }) });
    project.analyses.filter((a) => !a.forDashboard).forEach((a) => items.push({ label: a.title, icon: a.state, run: () => go({ name: "analysis", id: a.id }) }));
    project.dashboards.forEach((d) => items.push({ label: d.title, icon: "dash", run: () => go({ name: "dashboard", id: d.id }) }));
    items.push({ label: t("nav.sources"), icon: "db", run: () => go({ name: "sources" }) }, { label: t("nav.knowledge"), icon: "book", run: () => go({ name: "knowledge" }) }, { label: t("nav.journal"), icon: "clock", run: () => go({ name: "journal" }) });
  }
  (info?.projects ?? []).forEach((p) => items.push({ label: `${t("cmd.project")}: ${p.name}`, icon: p.kind === "files" ? "file" : "db", run: () => void openProject(p.path) }));
  items.push({ label: t("nav.guide"), icon: "book", run: () => go({ name: "guide" }) }, { label: t("nav.newProject"), icon: "plus", run: () => go({ name: "new" }) }, { label: t("nav.settings"), icon: "gear", run: () => go({ name: "settings" }) },
    { label: t("theme.toggle"), icon: "moon", run: () => void setSettings(toggledStyle(info?.settings)) },
    { label: t("panel.left"), icon: "pl", run: () => toggle("L") }, { label: t("panel.right"), icon: "pr", run: () => toggle("R") });
  const list = items.filter((i) => i.label.toLowerCase().includes(q.toLowerCase()));
  const close = () => { set({ cmd: false }); setQ(""); setIdx(0); };
  const pick = (i: number) => { const it = list[i]; close(); it?.run(); };
  useEffect(() => { if (open) setTimeout(() => inp.current?.focus(), 0); }, [open]);
  if (!open) return null;
  return (
    <Dialog title={t("cmd.title")} onClose={close} bare>
      <div id="cmd" onKeyDown={(e) => {
        if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(list.length - 1, i + 1)); }
        if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
        if (e.key === "Enter") { e.preventDefault(); pick(idx); }
      }}>
        <input ref={inp} placeholder={t("cmd.input")} aria-label={t("cmd.input")} value={q} onChange={(e) => { setQ(e.target.value); setIdx(0); }} autoComplete="off" />
        <div id="cl" role="listbox">
          {list.map((i, k) => (
            <button key={i.label + k} role="option" aria-selected={k === idx} className={k === idx ? "on" : ""} onClick={() => pick(k)}><Icon n={i.icon} />{i.label}</button>
          ))}
          {list.length === 0 && <p className="mut" style={{ padding: 12 }}>{t("cmd.none")}</p>}
        </div>
      </div>
    </Dialog>
  );
}

function CoreStopped() {
  const reason = useStore((s) => s.coreStopped);
  const [busy, setBusy] = useState(false);
  if (!reason) return null;
  return (
    <Dialog title={t("core.stopped.title")} onClose={() => {}} footer={<button className="btn pri" disabled={busy} onClick={() => { setBusy(true); void reconnectCore().finally(() => setBusy(false)); }}>{t("core.restart")}</button>}>
      <p>{t("core.stopped.text")}</p>
      {reason !== "stopped" && <p className="mut sm mt">{reason}</p>}
    </Dialog>
  );
}

function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return (
    <div id="toasts" role="status" aria-live="polite">
      {toasts.map((x) => (
        <div key={x.id} className={`toast ${x.kind}`}>
          <span>{x.text}{x.action && <button className="lnk" onClick={() => { dismissToast(x.id); x.action!.run(); }}>{x.action.label}</button>}</span>
          <button aria-label={t("common.close")} onClick={() => dismissToast(x.id)}><Icon n="x" /></button>
        </div>
      ))}
    </div>
  );
}

/** Уход с анализа или закрытие программы, пока запрос или параметры не сохранены: спрашиваем. */
function LeaveAsk() {
  const ask = useStore((s) => s.leaveAsk);
  const route = useStore((s) => s.route);
  const project = useStore((s) => s.project);
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => { if (!canCloseWindow()) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, []);
  if (!ask) return null;
  const close = () => set({ leaveAsk: null });
  return (
    <Dialog title={t("save.leave.title")} onClose={close} footer={<><button className="btn pri" onClick={close}>{t("save.leave.stay")}</button><button className="btn" onClick={() => {
      // уйти без сохранения: неудавшиеся сохранения этого анализа и открытые правки снимаются с учёта
      if (route.name === "analysis" && project) saves.clearAll(analysisKey(project.path, route.id));
      clearDirty();
      set({ leaveAsk: null });
      ask.action();
    }}>{t("save.leave.go")}</button></>}>
      <p>{t("save.leave.text", { what: ask.what.join(", ") })}</p>
    </Dialog>
  );
}

/** Закрытие программы: оболочка спрашивает, окно дописывает несохранённое и отвечает. */
function CloseAsk() {
  const [lost, setLost] = useState<string[]>([]);
  useEffect(() => onCloseRequest(async () => {
    const left = await prepareClose();
    setLost(left);
    return left.length === 0;
  }), []);
  if (!lost.length) return null;
  const stay = () => setLost([]);
  return (
    <Dialog title={t("close.title")} onClose={stay} footer={<><button className="btn pri" onClick={stay}>{t("save.leave.stay")}</button><button className="btn" onClick={() => void closeNow()}>{t("close.anyway")}</button></>}>
      <p>{t("close.text", { what: lost.join(", ") })}</p>
    </Dialog>
  );
}

export function App() {
  const phase = useStore((s) => s.phase);
  const fatal = useStore((s) => s.fatal);
  const route = useStore((s) => s.route);
  const project = useStore((s) => s.project);
  const rightKind = useStore((s) => s.rightKind);
  const textSize = useStore((s) => s.info?.settings.textSize);
  useStore((s) => s.info?.settings.language); // перерисовка при смене языка
  const p = usePanels();
  useEffect(() => { void boot(); }, []);
  useEffect(() => {
    // тёмная тема Windows включилась или выключилась: «Ночь» идёт за ней, если так выбрано
    const m = matchMedia("(prefers-color-scheme:dark)"), f = () => applyStyle(getState().info?.settings);
    m.addEventListener("change", f);
    const k = (e: KeyboardEvent) => {
      if (!e.ctrlKey || e.altKey || e.metaKey) return;
      const dir = e.key === "+" || e.key === "=" ? 1 : e.key === "-" ? -1 : e.key === "0" ? 0 : null;
      if (dir === null) return;
      e.preventDefault();
      const cur = getState().info?.settings.zoom ?? 100, next = dir === 0 ? 100 : nextZoom(cur, dir);
      if (next !== cur) void setSettings({ zoom: next });
    };
    addEventListener("keydown", k);
    return () => { m.removeEventListener("change", f); removeEventListener("keydown", k); };
  }, []);
  useEffect(() => {
    const r = document.documentElement;
    if (textSize && textSize !== "normal") r.dataset.text = textSize; else delete r.dataset.text;
  }, [textSize]);
  useEffect(() => {
    // верхняя полоса не двигается: прокручиваются только середина и правая панель (фокус и scrollIntoView не должны сдвигать корень)
    const root = document.getElementById("root")!;
    const back = () => { if (root.scrollTop || root.scrollLeft) { root.scrollTop = 0; root.scrollLeft = 0; } };
    root.addEventListener("scroll", back);
    return () => root.removeEventListener("scroll", back);
  }, []);
  useEffect(() => {
    // окно стало уже: панели втискиваются, чтобы середина не стала уже 460
    const on = () => refit(document.getElementById("win")?.clientWidth ?? innerWidth, getState().rightKind ?? "talk", !!getState().rightKind);
    addEventListener("resize", on);
    return () => removeEventListener("resize", on);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const st = getState();
      const typing = !!(e.target as HTMLElement | null)?.closest("input,textarea,select,[contenteditable=true],.cm-editor");
      if (!document.querySelector("dialog[open]") && tabKeyDown(e)) e.preventDefault();
      else if (e.ctrlKey && !e.altKey && e.key === "/" && !document.querySelector("dialog[open]")) { e.preventDefault(); set({ setSec: "keys" }); go({ name: "settings" }); }
      else if (e.ctrlKey && e.code === "KeyK") { e.preventDefault(); set({ cmd: !st.cmd }); }
      else if (e.ctrlKey && e.code === "KeyB") { e.preventDefault(); if (e.altKey) { if (st.rightKind) toggle("R"); } else toggle("L"); }
      else if (e.ctrlKey && e.code === "KeyJ" && st.route.name === "analysis") { e.preventDefault(); set({ passport: null }); toggle("R"); }
      else if (e.ctrlKey && e.code === "KeyN" && st.project && !typing) { e.preventDefault(); go({ name: "home" }); }
      else if (e.key === "Escape" && st.passport && !st.cmd && !document.querySelector("dialog[open]")) {
        closePassport(); // фокус вернёт сама панель: он уходит на число, с которого её открыли
      } else if (e.ctrlKey && e.code === "KeyZ" && !typing && st.project) { e.preventDefault(); void (e.shiftKey ? redo() : undo()); }
      else if (e.ctrlKey && e.code === "KeyY" && !typing && st.project) { e.preventDefault(); void redo(); }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);
  void getLang();
  void stateLabel;
  // у первого экрана и нового проекта без папки нет ни левой панели, ни названия проекта
  const full = !project || route.name === "start" || (route.name === "new" && !route.into);
  return (
    <div id="win" className={full || p.hL ? "noL" : ""} style={{ ["--lw" as string]: `${full || p.hL ? 0 : p.L}px` }}>
      <IconSprite />
      <Header full={full} />
      {phase === "boot" && <main id="main" className="full"><div className="bd rowfull"><Skeleton lines={4} /><BootNote /></div></main>}
      {phase === "fatal" && fatal && (
        <main id="main" className="full"><div className="fullscreen"><div><h1>{t("fatal.title")}</h1><ErrorBox error={fatal} onRetry={() => location.reload()} retryLabel={t("fatal.reload")} /></div></div></main>
      )}
      {phase === "ready" && (
        <>
          {!full && <Side />}
          <main id="main" tabIndex={-1} aria-label={t("main.label")} className={full ? "full" : ""}><Boundary kind="screen" resetKey={routeKey(route)}><Main /></Boundary></main>
          {!full && <Grip side="L" rkey={rightKind ?? "talk"} rightShown={!!rightKind} cls="gl" />}
        </>
      )}
      <Boundary kind="dialog" onClose={() => set({ leaveAsk: null })}><LeaveAsk /></Boundary>
      <Boundary kind="dialog"><CloseAsk /></Boundary>
      <Boundary kind="dialog" onClose={() => set({ cmd: false })}><Palette /></Boundary>
      <Boundary kind="dialog"><CoreStopped /></Boundary>
      {!full && <Boundary kind="dialog" onClose={() => set({ filesIn: null })}><FileIntake /></Boundary>}
      <Toasts />
    </div>
  );
}

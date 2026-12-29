// Открытые анализы и дашборды вкладками в верхней полосе. Ответ идёт независимо от того, какая вкладка на виду.
import { useEffect } from "react";
import { t } from "../i18n";
import { type TabRef, closeTab, openTab, pruneTabs, sameTab, stepTab, tabsOf, useTabs } from "../lib/tabs";
import { go } from "../store/actions";
import { type Route, getState, set, tabKey, useStore } from "../store/store";
import { Icon } from "./kit";

export const tabOfRoute = (r: Route): TabRef | null => (r.name === "analysis" || r.name === "dashboard" ? { kind: r.name, id: r.id } : null);
const show = (x: TabRef) => go({ name: x.kind, id: x.id });

export function shutTab(x: TabRef): void {
  const s = getState();
  if (!s.project) return;
  const now = tabOfRoute(s.route), path = s.project.path;
  if (!now || !sameTab(now, x)) { closeTab(path, x); return; }
  // закрывают открытую: сначала уходим (несохранённое спросит само), вкладка исчезает только после ухода
  const list = tabsOf(path), i = list.findIndex((y) => sameTab(y, x)), next = list[i + 1] ?? list[i - 1];
  set({ closing: x });
  if (next) show(next); else go({ name: "home" });
}
/** Горячие клавиши вкладок. true — клавиша обработана. */
export function tabKeyDown(e: KeyboardEvent): boolean {
  const s = getState();
  if (!e.ctrlKey || e.altKey || !s.project) return false;
  const now = tabOfRoute(s.route);
  if (e.key === "Tab") { const n = stepTab(tabsOf(s.project.path), now, e.shiftKey ? -1 : 1); if (n && !(now && sameTab(n, now))) show(n); return true; }
  if (e.code === "KeyW") { if (now) shutTab(now); return true; }
  return false;
}

export function Tabs() {
  const project = useStore((s) => s.project)!;
  const route = useStore((s) => s.route);
  const closing = useStore((s) => s.closing);
  const talks = useStore((s) => s.talks);
  const tabs = useTabs(project.path);
  const now = tabOfRoute(route);
  const nowKey = now ? tabKey(now.kind, now.id) : "";
  const names = new Map([...project.analyses.map((a) => [tabKey("analysis", a.id), a.title] as const), ...project.dashboards.map((d) => [tabKey("dashboard", d.id), d.title] as const)]);
  useEffect(() => { if (now && names.has(nowKey)) openTab(project.path, now); }, [nowKey, names.has(nowKey), project.path]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { pruneTabs(project.path, (x) => names.has(tabKey(x.kind, x.id))); }, [project]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (closing && !(now && sameTab(now, closing))) { closeTab(project.path, closing); set({ closing: null }); } }, [nowKey, closing]); // eslint-disable-line react-hooks/exhaustive-deps
  // открыли вкладку с готовым ответом: отметка снимается
  useEffect(() => { if (nowKey && talks[nowKey] === "ready") set((s) => { const x = { ...s.talks }; delete x[nowKey]; return { talks: x }; }); }, [nowKey, talks]);
  useEffect(() => { document.querySelector(`#tabs [aria-current=page]`)?.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }, [nowKey, tabs.length]);
  if (!tabs.length) return null;
  return (
    <nav id="tabs" aria-label={t("tab.list")}>
      {tabs.map((x) => {
        const k = tabKey(x.kind, x.id), name = names.get(k) ?? "", st = k === nowKey && talks[k] === "ready" ? undefined : talks[k];
        const word = st === "run" ? t("tab.run") : st === "wait" ? t("tab.wait") : st === "ready" ? t("tab.ready") : "";
        return (
          <span key={k} className={`tab ${k === nowKey ? "on" : ""}`} onMouseDown={(e) => { if (e.button === 1) { e.preventDefault(); shutTab(x); } }}>
            <button className="tt" aria-current={k === nowKey ? "page" : undefined} title={word ? `${name} · ${word}` : name} onClick={() => show(x)}>
              {st === "run" ? <Icon n="run" cls="spin" /> : st ? <i className={`tdot ${st}`} aria-hidden="true" /> : <Icon n={x.kind === "dashboard" ? "dash" : "chat"} />}
              <span>{name}</span>{word && <span className="sr"> ({word})</span>}
            </button>
            <button className="tx" aria-label={t("tab.close", { name })} title={t("tab.close", { name })} onClick={() => shutTab(x)}><Icon n="x" /></button>
          </span>
        );
      })}
    </nav>
  );
}

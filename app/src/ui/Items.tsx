// Действия с анализом и дашбордом целиком: переименовать, копировать, удалить, новый дашборд, выбор дашборда для плитки.
// Одни и те же окна открываются из списка слева и из шапки экрана.
import { useState } from "react";
import { call } from "../api/client";
import { t } from "../i18n";
import { analysisKey, dashboardKey, saves } from "../lib/queue";
import { drafts } from "../lib/draft";
import { forceGo, go, handleError, loadAnalysis, putAnalysis, putProject, toast, undo } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { Dialog, Icon, type MenuItem } from "./kit";

export interface ItemRef { kind: "analysis" | "dashboard"; id: string; title: string }
type Ask = { what: "rename" | "delete"; item: ItemRef };

const reread = async (path: string) => putProject(await call("project.get", { project: path }));
const TITLE_MAX = 120;

export async function createDashboard(title: string): Promise<string | null> {
  const path = getState().project!.path;
  try {
    const d = await call("dashboard.create", { project: path, title: title.trim() });
    set((s) => ({ dashboards: { ...s.dashboards, [d.id]: d } }));
    await reread(path);
    return d.id;
  } catch (e) { handleError(e); return null; }
}

async function copyItem(item: ItemRef): Promise<void> {
  const path = getState().project!.path;
  try {
    // несохранённое в оригинале сначала доходит до службы, иначе в копию попадёт прежнее
    await saves.idle(item.kind === "analysis" ? analysisKey(path, item.id) : dashboardKey(path, item.id));
    if (item.kind === "analysis") {
      const a = await call("analysis.copy", { project: path, analysis: item.id });
      putAnalysis(a); await reread(path); go({ name: "analysis", id: a.id }); toast(t("item.copied", { name: a.title }), "ok");
    } else {
      const d = await call("dashboard.copy", { project: path, dashboard: item.id });
      set((s) => ({ dashboards: { ...s.dashboards, [d.id]: d } })); await reread(path); go({ name: "dashboard", id: d.id }); toast(t("item.copied", { name: d.title }), "ok");
    }
  } catch (e) { handleError(e); }
}

async function renameItem(item: ItemRef, title: string): Promise<boolean> {
  const path = getState().project!.path;
  try {
    if (item.kind === "analysis") { await call("analysis.update", { project: path, analysis: item.id, title }); await loadAnalysis(item.id); }
    else {
      const d = await saves.run(dashboardKey(path, item.id), "title", () => call("dashboard.save", { project: path, dashboard: item.id, title }), t("item.rename"));
      set((s) => ({ dashboards: { ...s.dashboards, [d.id]: d } }));
    }
    await reread(path);
    return true;
  } catch (e) { handleError(e); return false; }
}

async function deleteItem(item: ItemRef): Promise<boolean> {
  const path = getState().project!.path;
  try {
    putProject(item.kind === "analysis" ? await call("analysis.delete", { project: path, analysis: item.id }) : await call("dashboard.delete", { project: path, dashboard: item.id }));
    if (item.kind === "dashboard") drafts.clear(`dash:${path}:${item.id}`);
    const r = getState().route;
    if (r.name === item.kind && r.id === item.id) forceGo({ name: "home" }); // экрана больше нет, спрашивать о несохранённом не о чем
    set((s) => { const a = { ...s.analyses }, d = { ...s.dashboards }; if (item.kind === "analysis") delete a[item.id]; else delete d[item.id]; return { analyses: a, dashboards: d }; });
    toast(t(item.kind === "analysis" ? "item.deleted.a" : "item.deleted.d", { name: item.title }), "ok", { label: t("common.undo"), run: () => void undo() });
    return true;
  } catch (e) { handleError(e); return false; }
}

/** Одно поле с названием: новое имя, новый дашборд. */
export function TitleDialog({ title, value = "", action, onSave, onClose }: { title: string; value?: string; action: string; onSave: (v: string) => Promise<boolean>; onClose: () => void }) {
  const [v, setV] = useState(value);
  const [busy, setBusy] = useState(false);
  const ok = v.trim().length > 0 && v.trim().length <= TITLE_MAX;
  const submit = async () => { if (!ok || busy) return; setBusy(true); if (await onSave(v.trim())) onClose(); else setBusy(false); };
  return (
    <Dialog title={title} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{t("common.cancel")}</button><button className="btn pri" disabled={!ok || busy} onClick={() => void submit()}>{action}</button></>}>
      <form className="fld" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <label htmlFor="item-title">{t("item.title")}</label>
        <input id="item-title" className="inp" autoFocus maxLength={TITLE_MAX} value={v} onFocus={(e) => e.target.select()} onChange={(e) => setV(e.target.value)} />
      </form>
    </Dialog>
  );
}

function DeleteDialog({ item, onClose }: { item: ItemRef; onClose: () => void }) {
  const used = useStore((s) => (item.kind === "analysis" ? s.project?.analyses.find((a) => a.id === item.id)?.dashboards : undefined)) ?? [];
  const [busy, setBusy] = useState(false);
  const yes = async () => { setBusy(true); if (await deleteItem(item)) onClose(); else setBusy(false); };
  return (
    <Dialog title={t(item.kind === "analysis" ? "item.delete.a" : "item.delete.d", { name: item.title })} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>{t("common.cancel")}</button><button className="btn dngb" disabled={busy} onClick={() => void yes()}>{t("common.delete")}</button></>}>
      <p>{t(item.kind === "analysis" ? "item.delete.a.text" : "item.delete.d.text")}</p>
      {used.length > 0 && <p className="note warning mt"><Icon n="warning" /><span>{t("item.delete.used", { names: used.map((x) => `«${x}»`).join(", ") })}</span></p>}
    </Dialog>
  );
}

/** Пункты меню и окна к ним. dialogs вставляется в разметку экрана один раз. */
export function useItemMenu(): { items: (item: ItemRef) => MenuItem[]; dialogs: React.ReactNode } {
  const [ask, setAsk] = useState<Ask | null>(null);
  const items = (item: ItemRef): MenuItem[] => [
    { label: t("item.rename"), run: () => setAsk({ what: "rename", item }) },
    { label: t("item.copy"), run: () => void copyItem(item) },
    { label: t("common.delete"), run: () => setAsk({ what: "delete", item }), danger: true, sep: true },
  ];
  const close = () => setAsk(null);
  const dialogs = ask && (ask.what === "delete" ? <DeleteDialog item={ask.item} onClose={close} />
    : <TitleDialog title={t("item.rename")} value={ask.item.title} action={t("common.save")} onSave={(v) => renameItem(ask.item, v)} onClose={close} />);
  return { items, dialogs };
}

export function NewDashboardDialog({ onClose, onMade }: { onClose: () => void; onMade?: (id: string) => void }) {
  const list = useStore((s) => s.project?.dashboards);
  const taken = (list ?? []).map((d) => d.title); // не в useStore: новый список на каждый показ зациклил бы окно
  let name = t("dash.defaultTitle");
  for (let n = 2; taken.includes(name); n++) name = `${t("dash.defaultTitle")} ${n}`;
  return <TitleDialog title={t("item.newDash")} value={name} action={t("common.create")} onClose={onClose}
    onSave={async (v) => { const id = await createDashboard(v); if (!id) return false; if (onMade) onMade(id); else go({ name: "dashboard", id }); return true; }} />;
}

/** «На дашборд»: куда именно. Сначала дашборды проекта, последним — новый. */
export function PinDialog({ title, onPick, onClose }: { title: string; onPick: (dashboard: string) => Promise<boolean>; onClose: () => void }) {
  const list = useStore((s) => s.project?.dashboards) ?? [];
  const [fresh, setFresh] = useState(list.length === 0);
  const [busy, setBusy] = useState(false);
  const pick = async (id: string) => { if (busy) return; setBusy(true); if (await onPick(id)) onClose(); else setBusy(false); };
  if (fresh) return <NewDashboardDialog onClose={() => (list.length ? setFresh(false) : onClose())} onMade={(id) => void pick(id)} />;
  return (
    <Dialog title={t("item.pin.title", { name: title })} onClose={onClose} footer={<button className="btn" onClick={onClose}>{t("common.cancel")}</button>}>
      <div className="list" style={{ maxHeight: 340, overflow: "auto" }}>
        {list.map((d) => <button key={d.id} className="li" disabled={busy} onClick={() => void pick(d.id)}><Icon n="dash" /><span className="grow">{d.title}</span></button>)}
        <button className="li" disabled={busy} onClick={() => setFresh(true)}><Icon n="plus" /><span className="grow">{t("item.newDash")}</span></button>
      </div>
    </Dialog>
  );
}

// Файл прямо в разговор: перетащили или выбрали кнопкой — тот же мастер чтения, потом файл выбран для вопроса.
import { useEffect, useRef, useState } from "react";
import { call, onFileDrop, pickFiles } from "../api/client";
import type { Source, TableRef } from "../api/types";
import { t } from "../i18n";
import { FileWizard } from "../screens/NewProject";
import { go, handleError, putProject, toast } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { Dialog, Icon } from "./kit";

const READS = /\.(xlsx|csv|tsv|txt|parquet)$/i;
const mounted: string[] = []; // поля вопроса на экране; файл достаётся последнему
export const composerOn = (id: string): (() => void) => { mounted.push(id); return () => { const i = mounted.lastIndexOf(id); if (i >= 0) mounted.splice(i, 1); }; };

export function takeFiles(paths: string[], to?: string): void {
  const { project, route, filesIn } = getState();
  if (!project || !paths.length || filesIn || route.name === "new") return;
  if (!project.trusted) return toast(t("fi.untrusted"), "error");
  const fine = paths.filter((p) => READS.test(p));
  if (fine.length < paths.length) toast(t("fi.bad"), "error");
  if (fine.length) set({ filesIn: { paths: fine, to: to ?? mounted[mounted.length - 1] ?? null } });
}
export async function chooseFiles(to: string): Promise<void> {
  try { takeFiles(await pickFiles("data", true), to); } catch (e) { handleError(e); }
}

/** Таблицы файлов проекта: у службы они все в источнике «local». */
async function fileTables(project: string): Promise<TableRef[]> {
  const { tables } = await call("table.list", { project, source: "local" });
  return tables.filter((x) => x.access).map((x) => ({ source: x.source, name: x.name }));
}

export function FileIntake() {
  const inn = useStore((s) => s.filesIn);
  const project = useStore((s) => s.project);
  const [over, setOver] = useState(false);
  const [left, setLeft] = useState<string[]>([]);
  const added = useRef<Source[]>([]);
  const before = useRef<Promise<TableRef[]>>(Promise.resolve([]));
  useEffect(() => { if (inn) { setLeft(inn.paths); added.current = []; before.current = fileTables(getState().project!.path).catch(() => []); } }, [inn]);
  useEffect(() => {
    const usable = () => { const s = getState(); return !!s.project && s.route.name !== "new" && !s.filesIn && !document.querySelector("dialog[open]"); };
    const stop = onFileDrop((paths) => { setOver(false); if (usable()) takeFiles(paths); }, (on) => setOver(on && usable()));
    // окно в браузере (разработка): события самой страницы; в программе их заменяет оболочка
    if (getState().tauri) return stop;
    const files = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files") && usable();
    const move = (e: DragEvent) => { if (files(e)) { e.preventDefault(); setOver(true); } };
    const leave = (e: DragEvent) => { if (!e.relatedTarget) setOver(false); };
    const drop = (e: DragEvent) => { if (!files(e)) return; e.preventDefault(); setOver(false); takeFiles([...e.dataTransfer!.files].map((f) => `C:\\Data\\${f.name}`)); };
    addEventListener("dragover", move); addEventListener("dragleave", leave); addEventListener("drop", drop);
    return () => { stop(); removeEventListener("dragover", move); removeEventListener("dragleave", leave); removeEventListener("drop", drop); };
  }, []);
  const finish = async (to: string | null) => {
    set({ filesIn: null });
    const list = added.current;
    if (!list.length || !project) return;
    try {
      const was = await before.current, all = await fileTables(project.path);
      const refs = all.filter((r) => !was.some((x) => x.name === r.name));
      const next = await call("project.get", { project: project.path });
      if (to) { putProject(next); set({ addPick: { to, refs } }); return; }
      const ready = !!getState().info?.model.configured && refs.length > 0;
      if (ready) set({ ask: refs }); // до показа поля: оно забирает выбор при появлении
      putProject(next);
      if (ready) toast(t("fi.done"), "ok");
      go({ name: ready ? "home" : "sources" });
    } catch (e) { handleError(e); }
  };
  if (over && !inn) return <div className="dropover" role="status"><div><Icon n="file" size={26} /><b>{t("fi.over")}</b></div></div>;
  if (!inn || !project || !left.length) return null;
  const next = (done?: Source) => {
    if (done) added.current = [...added.current, done];
    const rest = left.slice(1);
    if (rest.length) setLeft(rest); else void finish(inn.to);
  };
  return (
    <Dialog title={t("fi.title")} onClose={() => void finish(inn.to)} bare cls="filedlg">
      <FileWizard key={left[0]} project={project.path} ensure={async () => project.path} path={left[0]!} left={left.length - 1} onDone={next} onSkip={() => next()} onOther={(p) => setLeft([p, ...left.slice(1)])} />
    </Dialog>
  );
}

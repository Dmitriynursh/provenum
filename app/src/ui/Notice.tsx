import { useState } from "react";
import { t } from "../i18n";
import { loadDemo } from "../store/actions";
import { useStore } from "../store/store";
import { Icon } from "./kit";

/** Что человеку надо знать о проекте (Project.notice), например учебные данные не загрузились. Кнопка повторяет загрузку; этап берётся из job.progress.text. */
export function NoticeCard() {
  const project = useStore((s) => s.project);
  const jobs = useStore((s) => s.jobs);
  const demoJob = useStore((s) => s.demoJob);
  const [starting, setStarting] = useState(false);
  const loading = !!demoJob && !jobs[demoJob]?.finished;
  const busy = loading || starting;
  // идёт загрузка: показываем этап вместо общего «подождите», даже если заметки ещё нет
  if (!project?.notice && !loading) return null;
  const stage = demoJob ? jobs[demoJob]?.text : undefined;
  const retry = async () => { setStarting(true); try { await loadDemo(); } finally { setStarting(false); } };
  return (
    <div className={`note ${loading ? "not_checked" : "warning"}`} role="status" style={{ marginBottom: 16 }}>
      <Icon n={loading ? "run" : "warning"} cls={loading ? "spin" : ""} />
      <div className="grow">
        <p>{loading ? (stage ?? t("common.wait")) : project?.notice}</p>
        {project?.demo && !loading && (
          <p className="mt row wrap">
            <button className="btn" disabled={busy} onClick={() => void retry()}>{t("notice.retry")}</button>
          </p>
        )}
      </div>
    </div>
  );
}

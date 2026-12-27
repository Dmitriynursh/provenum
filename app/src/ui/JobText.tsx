import { useStore } from "../store/store";

/**
 * Текст хода задания из job.progress: что сейчас делает служба. Среди прочего «Первый раз читаю таблицу …»,
 * когда запросу впервые нужна таблица. Номер не задан — берётся последнее незавершённое задание.
 */
export function useJobText(job?: string | null): string | undefined {
  return useStore((s) => {
    if (job) { const j = s.jobs[job]; return j && !j.finished ? j.text || undefined : undefined; }
    const live = Object.values(s.jobs).filter((j) => !j.finished);
    return live.at(-1)?.text || undefined;
  });
}

/** Строка с ходом задания; нет текста — ничего не рисует. */
export function JobText({ job, cls = "mut sm" }: { job?: string | null; cls?: string }) {
  const text = useJobText(job);
  return text ? <p className={cls} aria-live="polite" data-job-text>{text}</p> : null;
}

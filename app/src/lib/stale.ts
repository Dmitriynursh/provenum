import type { Project } from "../api/types";

/** В проекте есть устаревшие анализы или дашборды: тогда предлагаем «Пересчитать». Считается по самому проекту, а не по запомненному ответу. */
export const hasStale = (p: Project | null | undefined): boolean => !!p && (p.analyses.some((a) => a.stale) || p.dashboards.some((d) => d.stale));

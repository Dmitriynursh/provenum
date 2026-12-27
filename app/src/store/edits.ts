import { call } from "../api/client";
import type { Param } from "../api/types";
import { t } from "../i18n";
import { drafts } from "../lib/draft";
import { analysisKey, saves } from "../lib/queue";
import { handleError, putAnalysis, putProject } from "./actions";

export const paramsKey = (project: string, analysis: string): string => `params:${project}:${analysis}`;

/**
 * Период, который нельзя отправить: не заполнен («Укажите период») или конец не позже начала. Человек проходит через такое состояние по пути:
 * оно не отправляется и ошибкой сохранения не считается, поле помечено, запуск ждёт верного периода.
 */
export function periodProblem(params: Param[]): { param: Param; kind: "missing" | "order" } | null {
  for (const p of params) {
    const v = p.value;
    if (p.type !== "date_range" || typeof v !== "object" || v === null || Array.isArray(v)) continue;
    if (!v.start || !v.end) return { param: p, kind: "missing" };
    if (v.end <= v.start) return { param: p, kind: "order" };
  }
  return null;
}
export const periodInvalid = (params: Param[]): Param | null => periodProblem(params)?.param ?? null;

/**
 * Правка параметров анализа поверх последнего введённого значения. Ответы службы приходят в любом порядке, на службе остаётся последнее.
 * Возвращает новый черновик и обещание: сохранилось ли (для неотправленного промежуточного состояния true: ошибки нет).
 */
export function editParams(project: string, analysis: string, stored: Param[], fn: (cur: Param[]) => Param[]): { next: Param[]; done: Promise<boolean> } {
  const dkey = paramsKey(project, analysis);
  const next = drafts.edit(dkey, stored, fn);
  if (periodInvalid(next)) return { next, done: Promise.resolve(true) };
  const qkey = analysisKey(project, analysis);
  const done = saves.run(qkey, "params", async () => {
    const a = await call("analysis.update", { project, analysis, params: next });
    if (saves.pending(qkey) <= 1) {
      putAnalysis(a);
      putProject(await call("project.get", { project }));
      drafts.clearIf(dkey, next); // человек ничего нового не ввёл: черновик больше не нужен
    }
  }, t("save.params")).then(() => true, (e) => {
    handleError(e);
    drafts.clear(dkey); saves.clear(qkey, "params"); // окно вернулось к сохранённому
    return false;
  });
  return { next, done };
}

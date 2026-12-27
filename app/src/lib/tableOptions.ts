// Что можно посчитать по таблице: служба изучает её один раз, ответ живёт до смены проекта или ошибки.
import { call, onEvent } from "../api/client";
import type { BuildOptions } from "../api/types";
import { t } from "../i18n";
import { waitJob } from "../store/actions";

const cache = new Map<string, Promise<BuildOptions>>();
export function tableOptions(project: string, source: string, table: string): Promise<BuildOptions> {
  const key = `${project}|${source}|${table}`;
  const old = cache.get(key);
  if (old) return old;
  const p = (async () => {
    const got = new Map<string, BuildOptions>();
    const off = onEvent((e) => { if (e.type === "build.options") got.set(e.job, e.options); }); // событие может прийти раньше номера задания
    try {
      const { job } = await call("dashboard.options", { project, source, table });
      await waitJob(job);
      const o = got.get(job);
      if (!o) throw { code: "internal", message: t("build.fail") };
      return o;
    } finally { off(); }
  })();
  cache.set(key, p);
  p.catch(() => cache.delete(key));
  return p;
}

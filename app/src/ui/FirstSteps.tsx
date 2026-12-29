// Подсказки первого запуска: три шага с отметками. Всё сделано или закрыто — больше не показываются.
import { t } from "../i18n";
import { go, setSettings } from "../store/actions";
import { useStore } from "../store/store";
import { Icon } from "./kit";

export function FirstSteps() {
  const project = useStore((s) => s.project)!;
  const off = useStore((s) => s.info?.settings.hintsOff);
  const model = !!useStore((s) => s.info?.model.configured);
  const data = project.sources.length > 0, asked = project.analyses.length > 0;
  if (off || project.demo || (data && model && asked)) return null;
  const steps = [
    { id: "data", ok: data, run: () => go({ name: "new", into: project.path }) },
    { id: "model", ok: model, run: () => go({ name: "settings" }) },
    { id: "ask", ok: asked, run: data && model ? () => document.getElementById("q-home")?.focus() : null },
  ] as const;
  const next = steps.find((s) => !s.ok)?.id;
  return (
    <section className="first" aria-label={t("hi.title")}>
      <header><b>{t("hi.title")}</b><button className="ib" aria-label={t("hi.close")} title={t("hi.close")} onClick={() => void setSettings({ hintsOff: true })}><Icon n="x" /></button></header>
      <ol>
        {steps.map((s, i) => (
          <li key={s.id} className={s.ok ? "ok" : s.id === next ? "now" : ""}>
            <span className="n">{s.ok ? <Icon n="chk" /> : i + 1}</span>
            <span className="grow"><b>{t(`hi.${s.id}`)}</b><small>{t(`hi.${s.id}.text`)}</small></span>
            {!s.ok && s.id === next && s.run && <button className="btn" onClick={s.run}>{t("hi.do")}</button>}
          </li>
        ))}
      </ol>
    </section>
  );
}

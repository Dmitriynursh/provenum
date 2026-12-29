import { NoticeCard } from "../ui/Notice";
import { useEffect, useState } from "react";
import { call } from "../api/client";
import type { AgentMode, HumanQuestion, TableRef } from "../api/types";
import { getLang, t } from "../i18n";
import { formatDate } from "../lib/format";
import { Spark } from "../ui/Spark";
import { go, handleError, loadAnalysis, putAnalysis, putProject } from "../store/actions";
import { getState, set, useStore } from "../store/store";
import { SourceBadge, Dot, Empty, Icon } from "../ui/kit";
import { show as showPanel } from "../lib/panels";
import { FirstSteps } from "../ui/FirstSteps";
import { Composer } from "./Composer";
import { BuildFromTable } from "./BuildDashboard";
import { NewDashboardDialog } from "../ui/Items";

export function ModelNeeded() {
  return (
    <div className="note not_checked" style={{ marginTop: 0 }}>
      <Icon n="eye" />
      <div className="grow">
        <p><b>{t("model.needed.title")}</b></p>
        <p className="sm mut">{t("model.needed.text")}</p>
        <p className="mt"><button className="btn pri" onClick={() => go({ name: "settings" })}>{t("model.connect")}</button></p>
      </div>
    </div>
  );
}

export async function startQuestion(text: string, mode: AgentMode, existing?: string, attachStep?: string, tables: TableRef[] = [], replaces?: string): Promise<boolean> {
  const project = getState().project?.path;
  if (!project) return false;
  try {
    let id = existing;
    if (!id) {
      const a = await call("analysis.create", { project, title: text.length > 70 ? `${text.slice(0, 67)}…` : text });
      putAnalysis(a);
      id = a.id;
    }
    showPanel("R");
    set({ passport: null });
    go({ name: "analysis", id });
    await loadAnalysis(id);
    const turn = await call("agent.start", { project, analysis: id, text, mode, ...(replaces ? { replaces } : {}), attach: [...(attachStep ? [{ kind: "step" as const, id: attachStep }] : []), ...tables.map((x) => ({ kind: "table" as const, id: x.name, source: x.source }))] });
    const cur = (await call("analysis.get", { project, analysis: id }));
    putAnalysis(cur.conversation.some((x) => x.id === turn.id) ? cur : { ...cur, conversation: [...cur.conversation, turn] });
    putProject(await call("project.get", { project }));
    return true;
  } catch (e) {
    handleError(e);
    return false;
  }
}
export function Home() {
  const project = useStore((s) => s.project)!;
  const configured = useStore((s) => s.info?.model.configured);
  const [questions, setQuestions] = useState<HumanQuestion[]>([]);
  const [build, setBuild] = useState(false);
  const [fresh, setFresh] = useState(false);
  useEffect(() => {
    void call("knowledge.list", { project: project.path }).then((r) => setQuestions(r.questions.filter((q) => !q.answer))).catch(() => {});
  }, [project.path, project.questions]);
  const create = async () => {
    try {
      const a = await call("analysis.create", { project: project.path, title: t("home.newAnalysis.title") });
      putAnalysis(a);
      putProject(await call("project.get", { project: project.path }));
      go({ name: "analysis", id: a.id });
    } catch (e) { handleError(e); }
  };
  const noSources = project.sources.length === 0;
  const demoLoading = useStore((s) => s.demoJob !== null);
  const lang = getLang();
  // недавнее: анализы и дашборды вместе, свежие сверху
  const recent = [
    ...project.analyses.filter((a) => !a.forDashboard).map((a) => ({ kind: "a" as const, id: a.id, title: a.title, state: a.stale ? ("stale" as const) : a.state, at: a.updatedAt, h: a.headline })),
    ...project.dashboards.map((d) => ({ kind: "d" as const, id: d.id, title: d.title, state: d.stale ? ("stale" as const) : d.state, at: d.refreshedAt ?? "", h: d.headline })),
  ].sort((x, y) => y.at.localeCompare(x.at)).slice(0, 8);
  return (
    <div className="bd rowfull">
      <div className="home">
        <h1>{t("home.title")}</h1>
        <NoticeCard />
        <FirstSteps />
        {!project.trusted && (
          <div className="note warning" style={{ marginBottom: 16 }}>
            <Icon n="warning" />
            <div className="grow"><p>{t("home.untrusted")}</p>
              <p className="mt"><button className="btn" onClick={() => void call("project.trust", { project: project.path }).then(putProject).catch(handleError)}>{t("home.trust")}</button></p></div>
          </div>
        )}
        {noSources && project.demo && (project.notice || demoLoading) ? null : noSources ? (
          <Empty title={t("home.noSources.title")} text={t("home.noSources.text")}>
            <button className="btn pri" onClick={() => go({ name: "new", into: project.path })}>{t("home.addSource")}</button>
          </Empty>
        ) : configured ? (
          <>
            <Composer id="home" rows={2} placeholder={t("home.placeholder")} onSend={(text, mode, tables) => void startQuestion(text, mode, undefined, undefined, tables)} />
            <div className="sug" style={{ marginTop: 8 }}>
              {[t("home.sug1"), t("home.sug2"), t("home.sug3")].map((s) => (
                <button key={s} onClick={() => { const el = document.getElementById("q-home") as HTMLTextAreaElement | null; if (el) { const set_ = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!; set_.call(el, s); el.dispatchEvent(new Event("input", { bubbles: true })); el.focus(); } }}>
                  <Icon n="arr" />{s}
                </button>
              ))}
            </div>
          </>
        ) : (
          // без ключа поля вопроса нет: одна строка объясняет почему, рядом кнопка подключения и путь без модели
          <div className="note not_checked" style={{ marginTop: 0 }}>
            <Icon n="eye" />
            <div className="grow row wrap" style={{ gap: "8px 12px" }}>
              <span>{t("home.noModel.line")}</span>
              <button className="btn" onClick={() => go({ name: "settings" })}>{t("model.connect")}</button>
              <button className="btn pri" onClick={() => void create()}><Icon n="code" />{t("home.newAnalysis.noModel")}</button>
            </div>
          </div>
        )}
        <div className="row wrap" style={{ marginTop: 12 }}>
          {!noSources && configured && <button className="btn" onClick={() => void create()}><Icon n="code" />{t("home.newAnalysis")}</button>}
          {!noSources && <button className="btn" title={t("build.entry.hint")} onClick={() => setBuild(true)}><Icon n="dash" />{t("build.entry")}</button>}
          {!noSources && <button className="btn quiet" onClick={() => setFresh(true)}><Icon n="plus" />{t("item.newDash")}</button>}
          <button className="btn quiet" onClick={() => go({ name: "new", into: project.path })}><Icon n="plus" />{t("home.addSource")}</button>
        </div>
        <div className="h2c">
          <section>
            <h2 className="t">{t("home.recent")}</h2>
            {recent.length === 0 ? (
              <Empty title={t("home.recent.empty.title")} text={t("home.recent.empty.text")} />
            ) : (
              <div>
                {recent.map((a) => (
                  <button key={`${a.kind}${a.id}`} className="ar" onClick={() => go(a.kind === "a" ? { name: "analysis", id: a.id } : { name: "dashboard", id: a.id })}>
                    <span className="ttl"><Dot state={a.state} /><b>{a.title}</b></span>
                    <span className="mut sm m2" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{a.h?.label && a.h.label !== a.title ? a.h.label : t(`state.${a.state}` as never)}</span>
                    {a.h?.spark && a.h.spark.length > 1 ? <Spark values={a.h.spark} /> : <span className="spk" />}
                    <span className="v num">{a.h?.display ?? ""}</span>
                  </button>
                ))}
              </div>
            )}
          </section>
          <section>
            {questions.length > 0 && (
              <>
                <h2 className="t">{t("home.waiting")} <span className="mut">{questions.length}</span></h2>
                {questions.map((q) => (
                  <button key={q.id} className="qi" onClick={() => go({ name: "knowledge" })}>
                    <b>{q.text}</b>
                    {q.affects && <span className="mut sm">{q.affects}</span>}
                  </button>
                ))}
              </>
            )}
            {project.sources.length > 0 && (
              <>
                <h2 className="t" style={{ marginTop: questions.length ? 24 : 0 }}>{t("home.data")}</h2>
                {project.sources.map((s) => (
                  <div key={s.id} className="row" style={{ minHeight: 30 }}>
                    <SourceBadge source={s} />
                    <span className="grow" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.name}</span>
                    <span className="mut sm">{s.dataUntil ? t("home.until", { date: formatDate(s.dataUntil, lang) }) : ""}</span>
                  </div>
                ))}
              </>
            )}
          </section>
        </div>
      </div>
      {build && <BuildFromTable onClose={() => setBuild(false)} />}
      {fresh && <NewDashboardDialog onClose={() => setFresh(false)} />}
    </div>
  );
}

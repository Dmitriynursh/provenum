import { call, pickFiles, showFolder } from "../api/client";
import { getLang, t } from "../i18n";
import { formatWhen } from "../lib/format";
import { go, handleError, openDemo, openProject, refreshInfo, toast } from "../store/actions";
import { set, useStore } from "../store/store";
import { Icon, MoreMenu } from "../ui/kit";
import { Mark } from "../ui/Mark";

/** Первый запуск и список проектов: слева синее поле с обещанием, справа с чего начать и проекты. */
export function Start() {
  const info = useStore((s) => s.info);
  const lang = getLang();
  const projects = info?.projects ?? [];
  const forget = async (path: string) => {
    try {
      const i = await call("project.forget", { path });
      set({ info: i });
      toast(t("start.forgotten"));
    } catch (e) {
      handleError(e);
      await refreshInfo().catch(() => {});
    }
  };
  const real = projects.filter((p) => !p.demo);
  const hasDemo = projects.some((p) => p.demo);
  const tag = (k: string) => (k === "files" ? "CSV" : k === "database" ? "PG" : k === "mixed" ? "PG" : "—");
  return (
    <div className="start" style={{ gridRow: "1 / -1" }}>
      <div className="fld0">
        <Mark cls="mk" stroke="#ffffff24" dot="#fff" />
        <h1>{t("start.promise")}</h1>
        <p>{t("start.lead")}</p>
      </div>
      <div className="rt0">
        <h2 className="big">{t("start.begin")}</h2>
        <div className="big2">
          <button onClick={() => go({ name: "new" })}>
            <Icon n="file" /><b>{t("start.files")}</b><span className="mut sm">{t("start.files.text")}</span>
          </button>
          <button onClick={() => go({ name: "new", stage: "db" })}>
            <Icon n="db" /><b>{t("start.db")}</b><span className="mut sm">{t("start.db.text")}</span>
          </button>
          <button onClick={() => void pickFiles("folder", false).then(([d]) => { if (d) void openProject(d); }).catch(handleError)}>
            <Icon n="folder" /><b>{t("start.open")}</b><span className="mut sm">{t("start.open.text")}</span>
          </button>
          {!hasDemo && (
            <button onClick={() => void openDemo()}>
              <Icon n="book" /><b>{t("start.demo")}</b><span className="mut sm">{t("start.demo.text")}</span>
            </button>
          )}
        </div>
        <h1 style={{ fontSize: "var(--f13)", fontWeight: 600, marginBottom: 6 }}>{t("start.title")}</h1>
        {projects.length === 0 && <p className="mut">{t("start.empty.text")}</p>}
        <div>
          {projects.map((p) => p.missing ? (
            <div key={p.path} className="pr miss">
              <Icon n="warning" cls="blocked" />
              <span><b>{p.name}</b><br /><span className="mut sm">{t("start.missing")}</span></span>
              <span className="row">
                <button className="btn" onClick={() => void openProject(p.path)}>{t("common.retry")}</button>
                <button className="btn" onClick={() => void forget(p.path)}>{t("start.forget")}</button>
              </span>
            </div>
          ) : (
            <div key={p.path} className="pr" style={{ gridTemplateColumns: "32px minmax(0,1fr) auto 28px" }}>
              <span className={`ft ${p.kind === "files" ? "c" : "db"}`} aria-hidden="true">{tag(p.kind)}</span>
              <button style={{ minWidth: 0 }} onClick={() => void openProject(p.path)}><b>{p.name}</b><br /><span className="mut sm">{t(`kind.${p.kind}` as never)}{p.demo ? ` · ${t("start.demoTag")}` : ""}</span></button>
              <span className="mut sm">{p.openedAt ? formatWhen(p.openedAt, lang) : ""}</span>
              <MoreMenu label={`${t("common.more")}: ${p.name}`} items={[
                { label: t("nav.showFolder"), run: () => void showFolder(p.path) },
                { label: `${t("start.forget")}. ${t("start.forget.note")}`, run: () => void forget(p.path), danger: true, sep: true },
              ]} />
            </div>
          ))}
        </div>
        {real.length === 0 && projects.length > 0 && <p className="mut sm" style={{ marginTop: 14 }}>{t("start.empty.text")}</p>}
        <p className="mut sm" style={{ marginTop: 26 }}>{t("start.privacy")}</p>
        <p style={{ marginTop: 10 }}><button className="btn quiet" onClick={() => go({ name: "settings" })}><Icon n="gear" />{t("nav.settings")}</button></p>
      </div>
    </div>
  );
}

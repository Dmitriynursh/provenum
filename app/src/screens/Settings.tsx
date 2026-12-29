import { StylePicker, ZoomRow } from "../ui/StylePicker";
import { useEffect, useRef, useState } from "react";
import { call, pickSave } from "../api/client";
import { getLang, t } from "../i18n";
import { formatMoney } from "../lib/format";
import { KEYS } from "../lib/keys";
import { go, handleError, putProject, refreshAll, setSettings, toast, waitJob } from "../store/actions";
import { set, useStore } from "../store/store";
import { Dialog, Icon, Seg, Toggle } from "../ui/kit";
import { ExternalSection } from "./External";
import { LimitsForm, ModelsSection } from "./Models";
import { TimeZoneSelect } from "../ui/TimeZoneSelect";

/** «Помощь»: технический отчёт о работе программы. Сначала можно прочитать, потом сохранить файлом; программа его никуда не отправляет. */
function HelpSection() {
  const [report, setReport] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const read = async () => { try { return await call("diag.report", {}); } catch (e) { toast(t("help.report.failed"), "error"); handleError(e); return null; } };
  const show = async () => { setBusy(true); const r = await read(); setBusy(false); if (r) setReport(r.text); };
  const save = async () => {
    setBusy(true);
    try {
      const r = await read();
      if (!r) return;
      const path = await pickSave(r.suggestedName, "txt");
      if (!path) return;
      const done = await call("diag.save", { path });
      toast(`${t("help.report.saved")}: ${done.path}`, "ok");
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <section id="sec-help">
      <h2>{t("help.title")}</h2>
      <p className="mut" style={{ marginTop: 4 }}>{t("help.report.text")}</p>
      <p className="row wrap mt">
        <button className="btn" disabled={busy} onClick={() => void show()}><Icon n="eye" />{t("help.report.show")}</button>
        <button className="btn" disabled={busy} onClick={() => void save()}><Icon n="down" />{t("help.report.save")}</button>
      </p>
      {report !== null && (
        <Dialog title={t("help.report.title")} onClose={() => setReport(null)} wide footer={<>
          <button className="btn" onClick={() => { void navigator.clipboard?.writeText(report); toast(t("common.copied")); }}><Icon n="copy" />{t("help.report.copy")}</button>
          <button className="btn pri" onClick={() => { setReport(null); void save(); }}><Icon n="down" />{t("help.report.save")}</button>
          <button className="btn" onClick={() => setReport(null)}>{t("common.close")}</button></>}>
          <p className="mut sm">{t("help.report.text")}</p>
          <pre className="code mt" tabIndex={0} aria-label={t("help.report.title")} style={{ maxHeight: 340, overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{report}</pre>
        </Dialog>
      )}
    </section>
  );
}

export function SettingsScreen() {
  const info = useStore((s) => s.info)!;
  const m = info.model;
  const lang = getLang();
  const project = useStore((s) => s.project);
  const [tz, setTz] = useState(project?.timezone ?? "");
  const [tzAsk, setTzAsk] = useState(false);
  const [recalc, setRecalc] = useState(false);
  const doRecalc = async () => {
    setRecalc(false);
    try {
      for (const card of project!.analyses) {
        const a = await call("analysis.get", { project: project!.path, analysis: card.id });
        for (const s of a.steps.filter((x) => x.kind === "sql" && x.sql)) { const { job } = await call("step.run", { project: project!.path, analysis: card.id, step: s.id }); await waitJob(job).catch(() => {}); }
      }
      await refreshAll();
      toast(t("tz.recalc.done"), "ok");
    } catch (e) { handleError(e); }
  };
  const applyTz = async () => {
    setTzAsk(false);
    try { putProject(await call("project.timezone", { project: project!.path, timezone: tz })); await refreshAll(); toast(t("settings.tz.done"), "ok"); if ((project?.analyses.length ?? 0) > 0) setRecalc(true); } catch (e) { handleError(e); }
  };
  const spentPct = Math.min(100, Math.round((Number(m.monthSpent) / (Number(m.monthLimit) || 1)) * 100));

  const [sec, setSec] = useState("model");
  const [q, setQ] = useState("");
  const body = useRef<HTMLDivElement>(null);
  const go_ = (id: string) => { setSec(id); document.getElementById(`sec-${id}`)?.scrollIntoView({ block: "start", behavior: "smooth" }); };
  const want = useStore((s) => s.setSec);
  useEffect(() => { if (want) { set({ setSec: null }); setSec(want); setTimeout(() => document.getElementById(`sec-${want}`)?.scrollIntoView({ block: "start" }), 0); } }, [want]);
  const SECS: [string, string, string][] = [["model", "spark", t("settings.model")], ["costs", "coin", t("settings.costs")], ["external", "plug", t("ext.title")], ["view", "sun", t("settings.view")], ["notify", "bell", t("set.notify")], ["keys", "keys", t("set.keys")], ["time", "clock", t("settings.time")], ["privacy", "lock", t("settings.privacyTitle")], ["help", "info", t("help.title")], ["about", "info", t("settings.about")]];
  // поиск по словам самих разделов: показаны только те, где они встретились; введённое в полях не ищется
  const [found, setFound] = useState<string[] | null>(null);
  const search = (v: string) => {
    setQ(v);
    const w = v.trim().toLowerCase().split(/\s+/).filter(Boolean);
    setFound(w.length ? SECS.filter(([id, , label]) => { const x = `${label} ${body.current?.querySelector(`#sec-${id}`)?.textContent ?? ""}`.toLowerCase(); return w.every((y) => x.includes(y)); }).map(([id]) => id) : null);
  };
  const hidden = found ? SECS.filter(([id]) => !found.includes(id)).map(([id]) => `#sec-${id}`).join(",") : "";
  const textSize = info.settings.textSize ?? "normal";
  return (
    <>
      <div className="top"><h1>{t("settings.title")}</h1></div>
      <div className="cols" style={{ gridTemplateColumns: "minmax(150px,200px) minmax(0,1fr)" }}>
        <nav className="sn" aria-label={t("settings.title")}>
          <input className="inp" type="search" aria-label={t("set.find")} placeholder={t("set.find")} value={q} onChange={(e) => search(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape" && q) { e.stopPropagation(); search(""); } }} />
          {SECS.filter(([id]) => !found || found.includes(id)).map(([id, ic, label]) => <button key={id} aria-current={sec === id ? "true" : undefined} onClick={() => go_(id)}><Icon n={ic} />{label}</button>)}
        </nav>
        <div style={{ padding: "24px 36px" }}>
          <div className="set" ref={body}>
            {hidden && <style>{`${hidden}{display:none}`}</style>}
            {found?.length === 0 && <p className="mut" role="status">{t("set.none")}</p>}
            <ModelsSection m={m} />
            <section id="sec-costs">
              <h2>{t("settings.costs")}</h2>
              <div className="row" style={{ margin: "8px 0 6px" }}><b className="num" style={{ fontSize: "var(--f22)", fontWeight: 600, letterSpacing: "-.02em" }}>{formatMoney(m.monthSpent, lang)}</b><span className="mut">{t("settings.spent.of", { limit: formatMoney(m.monthLimit, lang) })}</span></div>
              <div className="track" role="progressbar" aria-valuenow={spentPct} aria-label={t("settings.spent")}><i style={{ width: `${spentPct}%`, minWidth: 6, background: spentPct > 80 ? "var(--neg)" : undefined }} /></div>
              <LimitsForm m={m} />
            </section>
            <ExternalSection />
            <section id="sec-view">
              <h2>{t("settings.view")}</h2>
              <StylePicker settings={info.settings} />
              <ZoomRow value={info.settings.zoom ?? 100} />
              <div className="rw"><span>{t("settings.textSize")}</span><Seg<"normal" | "large" | "larger"> label={t("settings.textSize")} value={textSize} onChange={(v) => void setSettings({ textSize: v })} options={[{ id: "normal", label: t("settings.textSize.normal") }, { id: "large", label: t("settings.textSize.large") }, { id: "larger", label: t("settings.textSize.larger") }]} /></div>
              <div className="rw"><span>{t("settings.language")}</span><Seg<"ru" | "en"> label={t("settings.language")} value={info.settings.language} onChange={(v) => void setSettings({ language: v })} options={[{ id: "ru", label: "Русский" }, { id: "en", label: "English" }]} /></div>
            </section>
            <section id="sec-notify">
              <h2>{t("set.notify")}</h2>
              <div className="rw"><span>{t("set.notify.on")}<br /><span className="mut sm">{t("set.notify.hint")}</span></span><span><Toggle on={info.settings.notify !== false} label={t("set.notify.on")} onChange={(v) => void setSettings({ notify: v })} /></span></div>
              <div className="rw"><span>{t("set.hints")}</span><span><button className="btn" onClick={() => { void setSettings({ hintsOff: false }); toast(t("set.hints.shown")); }}>{t("set.hints.show")}</button></span></div>
            </section>
            <section id="sec-keys">
              <h2>{t("set.keys")}</h2>
              <dl className="keys">{KEYS.map((k) => <div key={k.what}><dt>{t(k.what)}</dt><dd>{k.keys.split("  ").map((x) => <kbd key={x}>{x}</kbd>)}</dd></div>)}</dl>
            </section>
            <section id="sec-time">
              <h2>{t("settings.time")}</h2>
              {project ? (
                <>
                  <div className="rw"><label htmlFor="p-tz">{t("settings.tz")}<br /><span className="mut sm">{t("settings.tz.hint")}</span></label><TimeZoneSelect id="p-tz" value={tz} onChange={setTz} /></div>
                  <p style={{ marginTop: 6 }}><button className="btn" disabled={tz === project.timezone} onClick={() => setTzAsk(true)}>{t("settings.tz.apply")}</button></p>
                </>
              ) : <p className="mut">{t("settings.time.noProject")}</p>}
            </section>
            <section id="sec-privacy">
              <h2>{t("settings.privacyTitle")}</h2>
              <p className="mut" style={{ marginTop: 4 }}>{t("settings.privacy")}</p>
              {project && <p style={{ marginTop: 8 }}><button className="btn" onClick={() => go({ name: "sources" })}><Icon n="db" />{t("nav.sources")}</button></p>}
            </section>
            <HelpSection />
            <section id="sec-about">
              <h2>{t("settings.about")}</h2>
              <p className="mut">{t("settings.version", { v: info.version })}</p>
              <p className="mt"><button className="btn" onClick={() => go({ name: "guide" })}><Icon n="book" />{t("nav.guide")}</button></p>
              <p className="mt"><button className="btn" onClick={() => go({ name: "start" })}>{t("settings.toProjects")}</button></p>
            </section>
          </div>
        </div>
      </div>
      {recalc && (
        <Dialog title={t("tz.recalc.title")} onClose={() => setRecalc(false)} footer={<><button className="btn" onClick={() => setRecalc(false)}>{t("tz.recalc.later")}</button><button className="btn pri" onClick={() => void doRecalc()}>{t("tz.recalc.do")}</button></>}>
          <p>{t("tz.recalc.text")}</p>
        </Dialog>
      )}
      {tzAsk && (
        <Dialog title={t("settings.tz.confirm.title")} onClose={() => setTzAsk(false)} footer={<><button className="btn" onClick={() => setTzAsk(false)}>{t("common.cancel")}</button><button className="btn pri" onClick={() => void applyTz()}>{t("settings.tz.confirm.do")}</button></>}>
          <p>{t("settings.tz.confirm.text", { from: project?.timezone ?? "", to: tz })}</p>
        </Dialog>
      )}
    </>
  );
}

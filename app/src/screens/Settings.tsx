import { useState } from "react";
import { useDirty } from "../lib/dirty";
import { call, pickSave, toRpcError } from "../api/client";
import type { ModelConfig, RpcError } from "../api/types";
import { getLang, has, t } from "../i18n";
import { formatMoney, splitDecimal } from "../lib/format";
import { go, handleError, putProject, refreshAll, refreshInfo, setSettings, toast, waitJob } from "../store/actions";
import { useStore } from "../store/store";
import { Dialog, Dot, ErrorBox, Icon, Seg } from "../ui/kit";
import { TimeZoneSelect } from "../ui/TimeZoneSelect";

const money = (s: string) => !!splitDecimal(s.replace(",", "."));
/** Сумма из службы «0.50» в русском виде «0,50»; обратно в службу уходит с точкой (save заменяет запятую). */
const local = (s: string) => (getLang() === "ru" ? s.replace(".", ",") : s);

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
  const [provider, setProvider] = useState<ModelConfig["provider"]>(m.provider ?? "anthropic");
  const [model, setModel] = useState(m.model ?? "");
  const [baseUrl, setBaseUrl] = useState(m.baseUrl ?? "");
  const [key, setKey] = useState("");
  const [turnLimit, setTurnLimit] = useState(local(m.turnLimit));
  const [monthLimit, setMonthLimit] = useState(local(m.monthLimit));
  const [price, setPrice] = useState(m.price ?? { input: "", cached: "", output: "" });
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testRes, setTestRes] = useState<"ok" | RpcError | null>(null);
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
  // форма модели изменена и не сохранена: в подписи только «настройки модели», значение ключа никуда не попадает
  const modelDirty = key !== "" || provider !== (m.provider ?? "anthropic") || model !== (m.model ?? "") || baseUrl !== (m.baseUrl ?? "") || turnLimit.replace(",", ".") !== m.turnLimit || monthLimit.replace(",", ".") !== m.monthLimit
    || JSON.stringify(price) !== JSON.stringify(m.price ?? { input: "", cached: "", output: "" });
  useDirty("settings-model", t("close.dirty.model"), modelDirty);
  const valid = model.trim() && money(turnLimit) && money(monthLimit) && (provider === "anthropic" || baseUrl.trim()) && (provider !== "anthropic" || m.hasKey || key.trim());
  const spentPct = Math.min(100, Math.round((Number(m.monthSpent) / (Number(m.monthLimit) || 1)) * 100));

  const save = async () => {
    setBusy(true);
    try {
      const cfg: ModelConfig = { provider, model: model.trim(), turnLimit: turnLimit.replace(",", "."), monthLimit: monthLimit.replace(",", "."), ...(provider === "openai_compat" ? { baseUrl: baseUrl.trim() } : {}), ...(key.trim() ? { key: key.trim() } : {}), ...(price.input && price.cached && price.output ? { price } : {}) };
      await call("model.configure", cfg);
      setKey("");
      await refreshInfo();
      toast(t("settings.model.saved"), "ok");
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  const test = async () => {
    setConfirm(false); setTesting(true); setTestRes(null);
    try { await call("model.test", {}); await refreshInfo(); setTestRes("ok"); toast(t("settings.model.testOk"), "ok"); } catch (e) { setTestRes(toRpcError(e)); } finally { setTesting(false); }
  };
  const forget = async () => {
    try { await call("model.forget", {}); setKey(""); await refreshInfo(); toast(t("settings.model.forgotten")); } catch (e) { handleError(e); }
  };
  const [sec, setSec] = useState("model");
  const go_ = (id: string) => { setSec(id); document.getElementById(`sec-${id}`)?.scrollIntoView({ block: "start", behavior: "smooth" }); };
  const SECS: [string, string, string][] = [["model", "spark", t("settings.model")], ["costs", "coin", t("settings.costs")], ["view", "sun", t("settings.view")], ["time", "clock", t("settings.time")], ["privacy", "lock", t("settings.privacyTitle")], ["help", "info", t("help.title")], ["about", "info", t("settings.about")]];
  const textSize = info.settings.textSize ?? "normal";
  const mst = m.configured ? (m.tested ? "clean" : "warning") : "not_checked";
  return (
    <>
      <div className="top"><h1>{t("settings.title")}</h1></div>
      <div className="cols" style={{ gridTemplateColumns: "minmax(150px,200px) minmax(0,1fr)" }}>
        <nav className="sn" aria-label={t("settings.title")}>
          {SECS.map(([id, ic, label]) => <button key={id} aria-current={sec === id ? "true" : undefined} onClick={() => go_(id)}><Icon n={ic} />{label}</button>)}
        </nav>
        <div style={{ padding: "24px 36px" }}>
          <div className="set">
            <form onSubmit={(e) => { e.preventDefault(); if (valid) void save(); }}>
              <section id="sec-model">
                <div className="row"><h2>{t("settings.model")}</h2><span className="grow" /><span className="stat"><Dot state={mst} />{m.configured ? (m.tested ? t("settings.model.status.ok") : t("settings.model.status.untested")) : t("settings.model.status.none")}</span></div>
                <p className="mut">{t("settings.model.lead")}</p>
                {!m.configured && <p className="mut sm" style={{ marginTop: 4 }}>{t("settings.steps")}</p>}
                {m.missing.filter((x) => x !== "provider").length > 0 && <p className="mut sm" style={{ marginTop: 4 }}>{t("settings.model.missing")} {m.missing.filter((x) => x !== "provider").map((x) => (has(`missing.${x}`) ? t(`missing.${x}` as never) : x)).join(", ")}</p>}
                <div className="pv" role="radiogroup" aria-label={t("settings.provider")}>
                  <button type="button" role="radio" aria-checked={provider === "anthropic"} onClick={() => setProvider("anthropic")}><b>{t("settings.provider.anthropic")}</b><span className="mut sm">{t("settings.provider.anthropic.text")}</span></button>
                  <button type="button" role="radio" aria-checked={provider === "openai_compat"} onClick={() => setProvider("openai_compat")}><b>{t("settings.provider.compat")}</b><span className="mut sm">{t("settings.provider.compat.text")}</span></button>
                </div>
                <div className="rw"><label htmlFor="m-name">{t("settings.model.name")}</label><input id="m-name" className="inp" value={model} onChange={(e) => setModel(e.target.value)} /></div>
                {provider === "openai_compat" && <div className="rw"><label htmlFor="m-url">{t("settings.baseUrl")}</label><div><input id="m-url" className="inp" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.example.com/v1" /><span className="mut sm">{t("settings.baseUrl.hint")}</span></div></div>}
                <div className="rw"><label htmlFor="m-key">{t("settings.key")}<br /><span className="mut sm">{t("settings.key.hint")}</span></label>
                  <input id="m-key" className="inp" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder={m.hasKey ? t("settings.key.saved") : ""} /></div>
                <details className="st" style={{ marginTop: 6 }}>
                  <summary><Icon n="chev" /><span>{t("settings.price")}</span></summary>
                  <div style={{ border: 0, margin: "4px 0 0" }}>
                    <p className="sm mut">{t("settings.price.hint")}</p>
                    <div className="fgrid mt">
                      {(["input", "cached", "output"] as const).map((k) => <div key={k} className="fld"><label htmlFor={`pr-${k}`}>{t(`settings.price.${k}` as never)}</label><input id={`pr-${k}`} className="inp" inputMode="decimal" value={price[k]} onChange={(e) => setPrice({ ...price, [k]: e.target.value })} /></div>)}
                    </div>
                  </div>
                </details>
                <div className="row wrap" style={{ marginTop: 12 }}>
                  <button className="btn pri" type="submit" disabled={!valid || busy}>{busy ? t("common.wait") : t("common.save")}</button>
                  <button className="btn" type="button" disabled={!m.configured || testing} onClick={() => setConfirm(true)}>{testing ? t("settings.model.testing") : t("settings.model.test")}</button>
                  {m.hasKey && <button className="btn dng" type="button" onClick={() => void forget()}>{t("settings.model.forget")}</button>}
                  <span className="mut sm">{t("settings.model.paidShort")}</span>
                </div>
                <p className="sr">{t("settings.model.paidTest")}</p>
                {!m.configured && !testRes && <p className="mut sm" style={{ marginTop: 8 }}>{t("settings.model.fillFirst")}</p>}
                {provider === "openai_compat" && !(price.input && price.cached && price.output) && <p className="mut sm" style={{ marginTop: 8 }}>{t("settings.price.need")}</p>}
                {testRes === "ok" && <div className="note clean" role="status"><Dot state="clean" /><div><p><b>{t("settings.test.ok.title")}</b></p><p className="sm">{t("settings.test.ok.text")}</p></div></div>}
                {testRes && testRes !== "ok" && <div style={{ marginTop: 10 }}><ErrorBox error={testRes} onRetry={() => setConfirm(true)} /></div>}
              </section>
              <section id="sec-costs">
                <h2>{t("settings.costs")}</h2>
                <div className="row" style={{ margin: "8px 0 6px" }}><b className="num" style={{ fontSize: "var(--f22)", fontWeight: 600, letterSpacing: "-.02em" }}>{formatMoney(m.monthSpent, lang)}</b><span className="mut">{t("settings.spent.of", { limit: formatMoney(m.monthLimit, lang) })}</span></div>
                <div className="track" role="progressbar" aria-valuenow={spentPct} aria-label={t("settings.spent")}><i style={{ width: `${spentPct}%`, minWidth: 6, background: spentPct > 80 ? "var(--neg)" : undefined }} /></div>
                <div className="rw" style={{ marginTop: 10 }}><label htmlFor="m-turn">{t("settings.turnLimit")}<br /><span className="mut sm">{t("settings.turnLimit.hint")}</span></label><input id="m-turn" className="inp" style={{ maxWidth: 140 }} inputMode="decimal" value={turnLimit} aria-invalid={!money(turnLimit)} onChange={(e) => setTurnLimit(e.target.value)} /></div>
                <div className="rw"><label htmlFor="m-month">{t("settings.monthLimit")}</label><input id="m-month" className="inp" style={{ maxWidth: 140 }} inputMode="decimal" value={monthLimit} aria-invalid={!money(monthLimit)} onChange={(e) => setMonthLimit(e.target.value)} /></div>
              </section>
            </form>
            <section id="sec-view">
              <h2>{t("settings.view")}</h2>
              <div className="rw"><span>{t("settings.theme")}</span><Seg<"light" | "dark" | "system"> label={t("settings.theme")} value={info.settings.theme} onChange={(v) => void setSettings({ theme: v })} options={[{ id: "system", label: t("settings.theme.system") }, { id: "light", label: t("settings.theme.light") }, { id: "dark", label: t("settings.theme.dark") }]} /></div>
              <div className="rw"><span>{t("settings.textSize")}</span><Seg<"normal" | "large" | "larger"> label={t("settings.textSize")} value={textSize} onChange={(v) => void setSettings({ textSize: v })} options={[{ id: "normal", label: t("settings.textSize.normal") }, { id: "large", label: t("settings.textSize.large") }, { id: "larger", label: t("settings.textSize.larger") }]} /></div>
              <div className="rw"><span>{t("settings.language")}</span><Seg<"ru" | "en"> label={t("settings.language")} value={info.settings.language} onChange={(v) => void setSettings({ language: v })} options={[{ id: "ru", label: "Русский" }, { id: "en", label: "English" }]} /></div>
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
      {confirm && (
        <Dialog title={t("settings.test.confirm.title")} onClose={() => setConfirm(false)} footer={<><button className="btn" onClick={() => setConfirm(false)}>{t("common.cancel")}</button><button className="btn pri" onClick={() => void test()}>{t("settings.test.confirm.do")}</button></>}>
          <p>{t("settings.test.confirm.text")}</p>
        </Dialog>
      )}
    </>
  );
}

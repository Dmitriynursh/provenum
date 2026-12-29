// Внешние инструменты (MCP): по умолчанию пусто, запуск программы и каждый инструмент включает человек.
import { useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { McpDraft, McpServer, RpcError } from "../api/types";
import { t } from "../i18n";
import { useDirty } from "../lib/dirty";
import { handleError, toast } from "../store/actions";
import { Dialog, ErrorBox, Icon, MoreMenu, Seg, Toggle } from "../ui/kit";

/** «ИМЯ=значение» по строкам; пустое значение — оставить сохранённое. */
export function readEnv(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) { const i = line.indexOf("="); const k = (i < 0 ? line : line.slice(0, i)).trim(); if (k) out[k] = i < 0 ? "" : line.slice(i + 1).trim(); }
  return out;
}

function Editor({ s, onDone, onCancel }: { s?: McpServer; onDone: (list: McpServer[]) => void; onCancel: () => void }) {
  const [name, setName] = useState(s?.name ?? ""), [kind, setKind] = useState<McpServer["kind"]>(s?.kind ?? "command");
  const [command, setCommand] = useState(s?.command ?? ""), [args, setArgs] = useState((s?.args ?? []).join("\n"));
  const keepEnv = (s?.envNames ?? []).map((x) => `${x}=`).join("\n");
  const [env, setEnv] = useState(keepEnv), [url, setUrl] = useState(s?.url ?? ""), [key, setKey] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState<RpcError | null>(null);
  useDirty("settings-ext", t("ext.title"), name !== (s?.name ?? "") || command !== (s?.command ?? "") || args !== (s?.args ?? []).join("\n") || env !== keepEnv || url !== (s?.url ?? "") || key !== "");
  const ok = !!name.trim() && (kind === "command" ? !!command.trim() : !!url.trim());
  const save = async () => {
    setBusy(true); setError(null);
    const d: McpDraft = { ...(s ? { id: s.id, on: s.on } : { on: true }), name: name.trim(), kind, ...(kind === "command" ? { command: command.trim(), args: args.split("\n").map((x) => x.trim()).filter(Boolean), env: readEnv(env) } : { url: url.trim(), ...(key.trim() ? { key: key.trim() } : {}) }) };
    try { const r = await call("mcp.save", d); toast(t("ext.saved"), "ok"); onDone(r.servers); } catch (e) { setError(toRpcError(e)); setBusy(false); }
  };
  return (
    <form className="mded" aria-label={s?.name ?? t("ext.add")} onSubmit={(e) => { e.preventDefault(); if (ok && !busy) void save(); }}>
      {!s && <p style={{ marginBottom: 8 }}><Seg label={t("ext.title")} value={kind} onChange={setKind} options={[{ id: "command", label: t("ext.kind.command") }, { id: "http", label: t("ext.kind.http") }]} /></p>}
      <div className="rw"><label htmlFor="x-name">{t("md.name")}</label><input id="x-name" className="inp" maxLength={60} value={name} onChange={(e) => setName(e.target.value)} /></div>
      {kind === "command" ? <>
        <div className="rw"><label htmlFor="x-cmd">{t("ext.command")}<br /><span className="mut sm">{t("ext.command.hint")}</span></label><input id="x-cmd" className="inp" spellCheck={false} value={command} onChange={(e) => setCommand(e.target.value)} /></div>
        <div className="rw"><label htmlFor="x-args">{t("ext.args")}</label><textarea id="x-args" className="inp" rows={3} spellCheck={false} value={args} onChange={(e) => setArgs(e.target.value)} /></div>
        <div className="rw"><label htmlFor="x-env">{t("ext.env")}{keepEnv && <><br /><span className="mut sm">{t("ext.env.kept", { names: s!.envNames.join(", ") })}</span></>}</label><textarea id="x-env" className="inp" rows={2} spellCheck={false} autoComplete="off" value={env} onChange={(e) => setEnv(e.target.value)} /></div>
      </> : <>
        <div className="rw"><label htmlFor="x-url">{t("ext.url")}</label><input id="x-url" className="inp" placeholder="https://example.com/mcp" value={url} onChange={(e) => setUrl(e.target.value)} /></div>
        <div className="rw"><label htmlFor="x-key">{t("ext.key")}</label><input id="x-key" className="inp" type="password" autoComplete="off" placeholder={s?.hasKey ? t("ext.keyKept") : ""} value={key} onChange={(e) => setKey(e.target.value)} /></div>
      </>}
      {error && <ErrorBox error={error} />}
      <p className="row mt"><button className="btn pri" type="submit" disabled={!ok || busy}>{t("common.save")}</button><button className="btn" type="button" onClick={onCancel}>{t("common.cancel")}</button></p>
    </form>
  );
}

export function ExternalSection() {
  const [list, setList] = useState<McpServer[]>([]);
  const [edit, setEdit] = useState<string | null>(null); // id или «new»
  const [run, setRun] = useState<McpServer | null>(null), [kill, setKill] = useState<McpServer | null>(null);
  const [busy, setBusy] = useState(""), [error, setError] = useState<{ id: string; e: RpcError } | null>(null);
  useEffect(() => { void call("mcp.list", {}).then((r) => setList(r?.servers ?? [])).catch(handleError); }, []);
  const act = async (p: Promise<{ servers: McpServer[] }>) => { try { setList((await p).servers); } catch (e) { handleError(e); } };
  const check = async (s: McpServer) => { setRun(null); setBusy(s.id); setError(null); try { setList((await call("mcp.check", { id: s.id })).servers); } catch (e) { setError({ id: s.id, e: toRpcError(e) }); } finally { setBusy(""); } };
  const setOn = (s: McpServer, on: boolean) => act(call("mcp.save", { id: s.id, name: s.name, kind: s.kind, on, ...(s.kind === "command" ? { command: s.command, args: s.args, env: Object.fromEntries(s.envNames.map((x) => [x, ""])) } : { url: s.url }) }));
  return (
    <section id="sec-external">
      <h2>{t("ext.title")}</h2>
      <p className="mut">{t("ext.lead")}</p>
      <p className="mut sm" style={{ marginTop: 4 }}>{t("ext.level")}</p>
      {list.map((s) => (edit === s.id ? <Editor key={s.id} s={s} onDone={(l) => { setList(l); setEdit(null); }} onCancel={() => setEdit(null)} /> : (
        <article key={s.id} className="mdc" aria-label={s.name}>
          <header><Icon n="plug" /><b>{s.name}</b><span className="mut sm url">{s.kind === "command" ? [s.command, ...s.args].join(" ") : s.url}</span><span className="grow" />
            {s.tools.length > 0 && <span className="mut sm">{t("ext.count", { n: s.tools.filter((x) => x.on).length, m: s.tools.length })}</span>}
            <Toggle on={s.on} label={`${t("ext.on")}: ${s.name}`} onChange={(v) => void setOn(s, v)} />
            <MoreMenu label={`${t("common.more")}: ${s.name}`} items={[{ label: t("md.edit"), run: () => setEdit(s.id) }, { label: t("md.remove"), danger: true, run: () => setKill(s) }]} /></header>
          <p className="row"><button className="btn quiet" disabled={!!busy} onClick={() => (s.kind === "command" ? setRun(s) : void check(s))}><Icon n="run" cls={busy === s.id ? "spin" : ""} />{busy === s.id ? t("ext.checking") : t("ext.check")}</button></p>
          {error?.id === s.id && <ErrorBox error={error.e} />}
          {s.tools.length === 0 ? <p className="mut sm">{t("ext.tools.none")}</p> : <><p className="sm mut">{t("ext.tools")}</p><ul className="exttools">{s.tools.map((x) => (
            <li key={x.name}><label><input type="checkbox" checked={x.on} onChange={(e) => void act(call("mcp.tools", { id: s.id, on: s.tools.filter((y) => (y.name === x.name ? e.target.checked : y.on)).map((y) => y.name) }))} /><span><b>{x.title || x.name}</b>{x.changed && <em> {t("ext.changed")}</em>}<small className="mut">{x.description}</small></span></label></li>))}</ul></>}
        </article>)))}
      {edit === "new" ? <Editor onDone={(l) => { setList(l); setEdit(null); }} onCancel={() => setEdit(null)} /> : <p className="mt"><button className="btn" onClick={() => setEdit("new")}><Icon n="plus" />{t("ext.add")}</button></p>}
      {run && <Dialog title={t("ext.check.title")} onClose={() => setRun(null)} footer={<><button className="btn" onClick={() => setRun(null)}>{t("common.cancel")}</button><button className="btn pri" onClick={() => void check(run)}>{t("ext.check.do")}</button></>}><p>{t("ext.check.text")}</p><pre className="code extargs mt">{[run.command, ...run.args].join(" ")}</pre></Dialog>}
      {kill && <Dialog title={t("ext.remove.title", { name: kill.name })} onClose={() => setKill(null)} footer={<><button className="btn" onClick={() => setKill(null)}>{t("common.cancel")}</button><button className="btn dng" onClick={() => { const k = kill; setKill(null); void act(call("mcp.remove", { id: k.id })); }}>{t("md.remove")}</button></>}><p>{t("ext.remove.text")}</p></Dialog>}
    </section>
  );
}

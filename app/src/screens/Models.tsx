// Подключения моделей: карточки поставщиков, свои модели из их списка, цены, проверка.
import { useState } from "react";
import { call, toRpcError } from "../api/client";
import type { ListedModel, ModelConnection, ModelDraft, ModelKind, ModelPrice, ModelStatus, RpcError } from "../api/types";
import { type Key, getLang, t, tp } from "../i18n";
import { useDirty } from "../lib/dirty";
import { splitDecimal } from "../lib/format";
import { handleError, setModel, toast } from "../store/actions";
import { Dialog, Dot, ErrorBox, Icon, MoreMenu } from "../ui/kit";
import { connName, missingWords } from "../ui/ModelPick";

export const KINDS: ModelKind[] = ["anthropic", "openai", "deepseek", "local", "custom"];
const NEEDS_KEY = new Set<ModelKind>(["anthropic", "openai", "deepseek"]);
export const local = (s: string): string => (getLang() === "ru" ? s.replace(".", ",") : s);
export const dot = (s: string): string => s.trim().replace(",", ".");
export const money = (s: string): boolean => !!splitDecimal(dot(s));
const kindName = (k: ModelKind) => t(`md.kind.${k}` as Key);
const priceWords = (p: ModelPrice) => t("md.price.known", { i: local(p.input), c: local(p.cached), o: local(p.output) });
const free = (p: ModelPrice) => [p.input, p.cached, p.output].every((x) => Number(x) === 0);
const NO_PRICE: ModelPrice = { input: "", cached: "", output: "" };

/** price: undefined — программа узнает её при сохранении, null — цены нет, нужна своя. own — вписанная человеком. */
interface Row { id: string; price: ModelPrice | null | undefined; own: ModelPrice | null }
const rowsOf = (c?: ModelConnection): Row[] => (c?.models ?? []).map((m) => ({ id: m.id, price: m.ownPrice ? undefined : m.price, own: m.ownPrice ? { input: local(m.price!.input), cached: local(m.price!.cached), output: local(m.price!.output) } : null }));
const okPrice = (p: ModelPrice) => money(p.input) && money(p.cached) && money(p.output);

function ModelRow({ r, kind, onChange, onRemove }: { r: Row; kind: ModelKind; onChange: (r: Row) => void; onRemove: () => void }) {
  const own = r.own ?? (r.price === null ? NO_PRICE : null);
  return (
    <li className="mdrow">
      <div className="row"><b className="grow">{r.id}</b>
        {!own && kind !== "local" && <button type="button" className="lnk sm" onClick={() => onChange({ ...r, own: r.price ? { input: local(r.price.input), cached: local(r.price.cached), output: local(r.price.output) } : NO_PRICE })}>{t("md.price.edit")}</button>}
        {r.own && r.price !== null && <button type="button" className="ib" aria-label={`${t("common.cancel")}: ${t("md.price.edit")}`} title={t("common.cancel")} onClick={() => onChange({ ...r, own: null })}><Icon n="undo" /></button>}
        <button type="button" className="ib" aria-label={`${t("md.remove")}: ${r.id}`} title={t("md.remove")} onClick={onRemove}><Icon n="x" /></button></div>
      {!own && r.price && <p className="mut sm">{free(r.price) ? t("md.price.free") : priceWords(r.price)}</p>}
      {own && (
        <div className="mdprice">
          {r.price === null && <p className="mut sm">{t("md.price.need")}</p>}
          <div className="row wrap">
            {(["input", "cached", "output"] as const).map((k) => <label key={k} className="sm">{t(`settings.price.${k}` as Key)}<input className="inp" inputMode="decimal" value={own[k]} aria-invalid={own[k] !== "" && !money(own[k])} onChange={(e) => onChange({ ...r, own: { ...own, [k]: e.target.value } })} /></label>)}
          </div>
          {kind === "custom" && !okPrice(own) && <button type="button" className="lnk sm" onClick={() => onChange({ ...r, own: { input: "0", cached: "0", output: "0" } })}>{t("md.price.own")}</button>}
        </div>
      )}
    </li>
  );
}

export function ModelEditor({ kind, conn, onDone, onCancel }: { kind: ModelKind; conn?: ModelConnection; onDone: (m: ModelStatus) => void; onCancel: () => void }) {
  const [name, setName] = useState(conn?.name ?? "");
  const [url, setUrl] = useState(conn?.baseUrl ?? "");
  const [key, setKey] = useState("");
  const [rows, setRows] = useState<Row[]>(() => rowsOf(conn));
  const [list, setList] = useState<ListedModel[] | null>(null);
  const [servers, setServers] = useState<{ name: string; baseUrl: string; models: ListedModel[] }[] | null>(null);
  const [q, setQ] = useState("");
  const [manual, setManual] = useState("");
  const [busy, setBusy] = useState<"" | "list" | "find" | "save">("");
  const [error, setError] = useState<RpcError | null>(null);
  const [id, setId] = useState(conn?.id);
  const hasUrl = kind === "local" || kind === "custom", hasKey = !!conn?.hasKey;
  const [first] = useState(() => JSON.stringify([conn?.name ?? "", conn?.baseUrl ?? "", rowsOf(conn)]));
  useDirty("settings-model", t("close.dirty.model"), key !== "" || manual !== "" || JSON.stringify([name, url, rows]) !== first);
  const need = [
    ...(NEEDS_KEY.has(kind) && !hasKey && !key.trim() ? [t("md.need.key")] : []),
    ...(hasUrl && !url.trim() ? [t("md.need.url")] : []),
    ...(!rows.length && !manual.trim() ? [t("md.need.model")] : []),
    ...(rows.some((r) => (r.own ?? (r.price === null ? NO_PRICE : null)) && !okPrice(r.own ?? NO_PRICE)) ? [t("md.need.price")] : []),
  ];
  const add = (m: string, price: Row["price"]) => setRows((c) => (c.some((x) => x.id === m) ? c : [...c, { id: m, price, own: null }]));
  const drop = (m: string) => setRows((c) => c.filter((x) => x.id !== m));
  const addManual = () => { const v = manual.trim(); if (v) { add(v, list?.find((x) => x.id === v)?.price); setManual(""); } };
  const conn_ = () => ({ ...(id ? { id } : {}), kind, ...(hasUrl && url.trim() ? { baseUrl: url.trim() } : {}), ...(key.trim() ? { key: key.trim() } : {}) });
  const load = async () => {
    setBusy("list"); setError(null);
    try {
      const { models } = await call("model.list", conn_());
      setList(models);
      setRows((c) => c.map((r) => { const m = models.find((x) => x.id === r.id); return m ? { ...r, price: m.price } : r; }));
    } catch (e) { setError(toRpcError(e)); } finally { setBusy(""); }
  };
  const find = async () => {
    setBusy("find"); setError(null);
    try {
      const got = (await call("model.local", {})).servers;
      setServers(got);
      if (got.length === 1) { setUrl(got[0]!.baseUrl); setList(got[0]!.models); }
    } catch (e) { setError(toRpcError(e)); } finally { setBusy(""); }
  };
  const save = async () => {
    const left = manual.trim(); // вписали название и сразу «Сохранить»: оно тоже добавлено
    const all = left && !rows.some((r) => r.id === left) ? [...rows, { id: left, price: undefined, own: null }] : rows;
    setBusy("save"); setError(null);
    try {
      const draft: ModelDraft = { ...conn_(), name: name.trim(), models: all.map((r) => ({ id: r.id, ...(r.own ? { price: { input: dot(r.own.input), cached: dot(r.own.cached), output: dot(r.own.output) } } : {}) })) };
      const st = await call("model.save", draft);
      setModel(st);
      setKey(""); setManual("");
      const known = new Set((conn ? [conn.id] : []).concat(id ? [id] : []));
      const now = st.connections?.find((c) => known.has(c.id)) ?? st.connections?.[st.connections.length - 1];
      const lacks = now?.models.some((m) => m.missing.includes("price"));
      if (now && lacks) { setId(now.id); setRows(rowsOf(now)); toast(t("md.price.need"), "error"); return; } // сохранено, но работать модель без цены не будет
      toast(t("md.saved"), "ok");
      onDone(st);
    } catch (e) { setError(toRpcError(e)); } finally { setBusy(""); }
  };
  const shown = (list ?? []).filter((m) => `${m.id} ${m.name}`.toLowerCase().includes(q.trim().toLowerCase()));
  const can = !busy && (!NEEDS_KEY.has(kind) || hasKey || !!key.trim()) && (!hasUrl || !!url.trim());
  return (
    <form className="mded" aria-label={t(conn ? "md.change" : "md.new", { kind: kindName(kind) })} onSubmit={(e) => { e.preventDefault(); if (!need.length && !busy) void save(); }}>
      <h3>{t(conn ? "md.change" : "md.new", { kind: kindName(kind) })}</h3>
      {kind === "local" && (
        <div className="row wrap mdfind"><button type="button" className="btn" disabled={!!busy} onClick={() => void find()}><Icon n="find" />{busy === "find" ? t("md.finding") : t("md.find")}</button>
          {servers && servers.length === 0 && <span className="mut sm" role="status">{t("md.find.none")}</span>}
          {servers && servers.length > 1 && servers.map((s) => <button type="button" key={s.baseUrl} className={`btn ${s.baseUrl === url ? "on" : ""}`} aria-pressed={s.baseUrl === url} onClick={() => { setUrl(s.baseUrl); setList(s.models); }}>{t("md.find.use", { name: s.name, n: tp("md.models.count", s.models.length) })}</button>)}</div>
      )}
      {hasUrl && <div className="rw"><label htmlFor="m-url">{t(kind === "local" ? "md.url.local" : "md.url")}</label><div><input id="m-url" className="inp" value={url} onChange={(e) => { setUrl(e.target.value); setList(null); }} placeholder={kind === "local" ? "http://127.0.0.1:11434/v1" : "https://api.example.com/v1"} />
        {kind === "custom" && <span className="mut sm">{/^http:\/\//i.test(url.trim()) && !/^http:\/\/(localhost|127\.|\[::1\])/i.test(url.trim()) ? t("md.http") : t("settings.baseUrl.hint")}</span>}</div></div>}
      {kind !== "local" && <div className="rw"><label htmlFor="m-key">{t("settings.key")}<br /><span className="mut sm">{t("settings.key.hint")}</span></label>
        <input id="m-key" className="inp" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder={hasKey ? t("settings.key.saved") : ""} /></div>}
      <div className="rw mdtop"><span>{t("md.models")}<br /><span className="mut sm">{t("md.models.hint")}</span></span>
        <div>
          {rows.length > 0 && <ul className="mdrows">{rows.map((r) => <ModelRow key={r.id} r={r} kind={kind} onChange={(n) => setRows((c) => c.map((x) => (x.id === r.id ? n : x)))} onRemove={() => drop(r.id)} />)}</ul>}
          <div className="row wrap"><button type="button" className="btn" disabled={!can} onClick={() => void load()}><Icon n="down" />{busy === "list" ? t("md.loading") : t("md.load")}</button>{kind !== "local" && <span className="mut sm">{t("md.load.free")}</span>}</div>
          {list && list.length === 0 && <p className="mut sm mt" role="status">{t("md.listEmpty")}</p>}
          {list && list.length > 0 && (
            <div className="mdlist">
              {list.length > 6 && <input className="inp" type="search" aria-label={t("md.search")} placeholder={t("md.search")} value={q} onChange={(e) => setQ(e.target.value)} />}
              <ul>{shown.map((m) => <li key={m.id}><label><input type="checkbox" checked={rows.some((r) => r.id === m.id)} onChange={(e) => (e.target.checked ? add(m.id, m.price) : drop(m.id))} /><span>{m.name || m.id}{m.name && m.name !== m.id && <small className="mut">{m.id}</small>}</span></label></li>)}</ul>
            </div>
          )}
          <div className="row mdman"><input id="m-name" className="inp" aria-label={t("md.manual")} placeholder={t("md.manual")} value={manual} onChange={(e) => setManual(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && manual.trim()) { e.preventDefault(); addManual(); } }} /><button type="button" className="btn" disabled={!manual.trim()} onClick={addManual}>{t("md.manual.add")}</button></div>
        </div></div>
      <div className="rw"><label htmlFor="m-title">{t("md.name")}<br /><span className="mut sm">{t("md.name.hint")}</span></label><input id="m-title" className="inp" maxLength={60} placeholder={kindName(kind)} value={name} onChange={(e) => setName(e.target.value)} /></div>
      {error && <ErrorBox error={error} />}
      <div className="row wrap mt"><button className="btn pri" type="submit" disabled={need.length > 0 || !!busy}>{busy === "save" ? t("common.wait") : t("common.save")}</button><button className="btn" type="button" onClick={onCancel}>{t("common.cancel")}</button>
        {need.length > 0 && <span className="mut sm">{t("md.save.need", { what: need.join(", ") })}</span>}</div>
    </form>
  );
}

export function KindCards({ onPick }: { onPick: (k: ModelKind) => void }) {
  return <div className="mdkinds">{KINDS.map((k) => <button type="button" key={k} onClick={() => onPick(k)}><b>{kindName(k)}</b><span className="mut sm">{t(`md.kind.${k}.text` as Key)}</span></button>)}</div>;
}

export function ModelsSection({ m }: { m: ModelStatus }) {
  const conns = m.connections ?? [];
  const [edit, setEdit] = useState<{ kind: ModelKind; id?: string } | null>(null);
  const [adding, setAdding] = useState(false);
  const [ask, setAsk] = useState<{ c: ModelConnection; model: string } | null>(null);
  const [kill, setKill] = useState<ModelConnection | null>(null);
  const [testing, setTesting] = useState("");
  const [res, setRes] = useState<{ key: string; error: RpcError | null } | null>(null);
  const use = async (connection: string, model: string) => { try { setModel(await call("model.use", { connection, model })); toast(t("mp.set", { name: model }), "ok"); } catch (e) { handleError(e); } };
  const test = async (c: ModelConnection, model: string) => {
    const key = `${c.id}/${model}`;
    setAsk(null); setTesting(key); setRes(null);
    try { setModel(await call("model.test", { connection: c.id, model })); setRes({ key, error: null }); } catch (e) { setRes({ key, error: toRpcError(e) }); } finally { setTesting(""); }
  };
  const remove = async (c: ModelConnection) => { setKill(null); try { setModel(await call("model.remove", { connection: c.id })); toast(t("md.removed")); } catch (e) { handleError(e); } };
  const done = () => { setEdit(null); setAdding(false); };
  return (
    <section id="sec-model">
      <h2>{t("settings.model")}</h2>
      <p className="mut">{t("md.lead")}</p>
      {conns.map((c) => (edit?.id === c.id ? <ModelEditor key={c.id} kind={c.kind} conn={c} onDone={done} onCancel={done} /> : (
        <article key={c.id} className="mdc" aria-label={connName(c)}>
          <header><Icon n="spark" /><b>{connName(c)}</b>{c.name && <span className="mut sm">{kindName(c.kind)}</span>}{c.baseUrl && <span className="mut sm url">{c.baseUrl}</span>}<span className="grow" />
            <button className="btn quiet" onClick={() => setEdit({ kind: c.kind, id: c.id })}><Icon n="edit" />{t("md.edit")}</button>
            <MoreMenu label={`${t("common.more")}: ${connName(c)}`} items={[{ label: t("md.remove"), danger: true, run: () => setKill(c) }]} /></header>
          <ul>{c.models.map((x) => {
            const key = `${c.id}/${x.id}`, on = m.active?.connection === c.id && m.active.model === x.id, no = x.missing.length > 0;
            return (
              <li key={x.id}>
                <div className="row wrap"><Dot state={no ? "not_checked" : x.tested ? "clean" : "warning"} /><b className="mdid">{x.id}</b>
                  <span className="mut sm">{no ? t("mp.need", { what: missingWords(x.missing) }) : x.tested ? t("md.tested") : t("md.untested")}</span><span className="grow" />
                  {on ? <span className="mdon">{t("md.active")}</span> : !no && <button className="btn quiet" onClick={() => void use(c.id, x.id)}>{t("md.use")}</button>}
                  {!no && <button className="btn quiet" disabled={!!testing} onClick={() => (x.price && free(x.price) ? void test(c, x.id) : setAsk({ c, model: x.id }))}>{testing === key ? t("settings.model.testing") : t("md.test")}</button>}</div>
                {x.price && <p className="mut sm">{c.kind === "local" ? t("md.price.free") : priceWords(x.price)}</p>}
                {res?.key === key && (res.error ? <ErrorBox error={res.error} /> : <div className="note clean" role="status"><Dot state="clean" /><div><p><b>{t("settings.test.ok.title")}</b></p><p className="sm">{t("settings.test.ok.text")}</p></div></div>)}
              </li>
            );
          })}</ul>
        </article>
      )))}
      {edit && !edit.id ? <ModelEditor key={edit.kind} kind={edit.kind} onDone={done} onCancel={() => { setEdit(null); setAdding(conns.length > 0); }} />
        : conns.length === 0 || adding ? <><p className="mt"><b>{t(conns.length ? "md.add" : "md.first")}</b></p><KindCards onPick={(kind) => setEdit({ kind })} />{adding && <p><button className="btn" onClick={() => setAdding(false)}>{t("common.cancel")}</button></p>}</>
          : !edit && <p className="mt"><button className="btn" onClick={() => setAdding(true)}><Icon n="plus" />{t("md.add")}</button></p>}
      {ask && <Dialog title={t("settings.test.confirm.title")} onClose={() => setAsk(null)} footer={<><button className="btn" onClick={() => setAsk(null)}>{t("common.cancel")}</button><button className="btn pri" onClick={() => void test(ask.c, ask.model)}>{t("settings.test.confirm.do")}</button></>}><p>{t("settings.test.confirm.text")}</p></Dialog>}
      {kill && <Dialog title={t("md.remove.title", { name: connName(kill) })} onClose={() => setKill(null)} footer={<><button className="btn" onClick={() => setKill(null)}>{t("common.cancel")}</button><button className="btn dng" onClick={() => void remove(kill)}>{t("md.remove")}</button></>}><p>{t("md.remove.text")}</p></Dialog>}
    </section>
  );
}

export function LimitsForm({ m }: { m: ModelStatus }) {
  const [turn, setTurn] = useState(local(m.turnLimit)), [month, setMonth] = useState(local(m.monthLimit)), [busy, setBusy] = useState(false);
  const dirty = dot(turn) !== m.turnLimit || dot(month) !== m.monthLimit, ok = money(turn) && money(month);
  useDirty("settings-limits", t("close.dirty.model"), dirty);
  const save = async () => { setBusy(true); try { const st = await call("model.limits", { turnLimit: dot(turn), monthLimit: dot(month) }); setModel(st); setTurn(local(st.turnLimit)); setMonth(local(st.monthLimit)); toast(t("md.lim.saved"), "ok"); } catch (e) { handleError(e); } finally { setBusy(false); } };
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (ok && dirty) void save(); }}>
      <div className="rw" style={{ marginTop: 10 }}><label htmlFor="m-turn">{t("settings.turnLimit")}<br /><span className="mut sm">{t("settings.turnLimit.hint")}</span></label><input id="m-turn" className="inp" style={{ maxWidth: 140 }} inputMode="decimal" value={turn} aria-invalid={!money(turn)} onChange={(e) => setTurn(e.target.value)} /></div>
      <div className="rw"><label htmlFor="m-month">{t("settings.monthLimit")}</label><input id="m-month" className="inp" style={{ maxWidth: 140 }} inputMode="decimal" value={month} aria-invalid={!money(month)} onChange={(e) => setMonth(e.target.value)} /></div>
      {dirty && <p className="mt"><button className="btn pri" type="submit" disabled={!ok || busy}>{t("md.lim.save")}</button></p>}
    </form>
  );
}

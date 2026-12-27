import { useCallback, useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { AnswerEffect, Fact, HumanQuestion, RpcError, TableInfo } from "../api/types";
import { t, tp } from "../i18n";
import { go, handleError, putProject, toast } from "../store/actions";
import { getState, useStore } from "../store/store";
import { useDirty } from "../lib/dirty";
import { Dot, Empty, ErrorBox, Icon, Seg, Skeleton, radioKeys } from "../ui/kit";
import { QuestionCard, RecalcOffer } from "../ui/QuestionCard";

type Filter = "all" | "firm" | "assumed";

/** Имя источника для человека: в факте лежит внутренний номер. */
const srcName = (id: string) => getState().project?.sources.find((s) => s.id === id)?.name ?? id;

const factState = (s: Fact["status"]) => (s === "assumed" ? "warning" : s === "verified" ? "clean" : s === "confirmed" ? "accepted" : s === "rejected" ? "blocked" : "stale") as "warning" | "clean" | "accepted" | "blocked" | "stale";

/** Откуда известно без повтора статуса: «Проверено по данным» уже сказало «по данным». */
const basisTail = (b: string) => b.replace(/^(по данным|from the data)[:;,.]?\s*/i, "");

/** Строка таблицы фактов. Редкие действия видны при наведении и при фокусе с клавиатуры. */
export function FactRow({ f, project, onChange }: { f: Fact; project: string; onChange: () => void }) {
  const [edit, setEdit] = useState<string | null>(null);
  const resolve = async (action: "confirm" | "reject" | "edit", text?: string) => {
    try {
      if (f.note) await call("knowledge.note", { project, id: f.id, text: text ?? f.text });
      else await call("knowledge.resolve", { project, fact: f.id, action, text });
      setEdit(null); onChange();
    } catch (e) { handleError(e); }
  };
  const drop = async () => {
    try { await call("knowledge.noteDelete", { project, id: f.id }); toast(t("knowledge.note.deleted"), "ok"); onChange(); } catch (e) { handleError(e); }
  };
  useDirty(`fact:${f.id}`, t("close.dirty.fact"), edit !== null && edit !== f.text);
  const firm = f.status === "confirmed" || f.status === "verified";
  return (
    <tr className={`h ${edit !== null ? "on" : ""}`}>
      <td style={{ whiteSpace: "normal" }}>
        {edit === null ? (
          <span className="row" style={{ alignItems: "center" }}><span style={{ display: "grid" }}><Dot state={factState(f.status)} label={t(`fact.${f.status}` as never)} /></span><b style={{ fontWeight: 500 }}>{f.text}</b></span>
        ) : (
          <form className="row" onSubmit={(e) => { e.preventDefault(); if (edit.trim()) void resolve("edit", edit.trim()); }}>
            <input className="inp" autoFocus aria-label={t("knowledge.editFact")} value={edit} onChange={(e) => setEdit(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setEdit(null); } }} />
            <button className="btn pri" type="submit">{t("common.save")}</button>
          </form>
        )}
      </td>
      <td className="mut">{f.note && !f.source ? t("knowledge.note.project") : srcName(f.source)}{f.table ? `, ${f.table}` : ""}{f.column ? `.${f.column}` : ""}</td>
      <td className="mut" style={{ whiteSpace: "normal" }}>{f.note ? t("knowledge.note.by") : t(`fact.${f.status}` as never)}{basisTail(f.basis) ? ` · ${basisTail(f.basis)}` : ""}</td>
      <td className="mut">{f.note ? (f.basis ? "" : t("knowledge.note.reads")) : f.uses !== undefined ? (f.uses > 0 ? tp("knowledge.uses", f.uses) : t("knowledge.uses.none")) : f.affectsNumbers ? t("knowledge.affects") : ""}</td>
      <td className="e">
        <span className="acts">
          {!firm && f.status !== "rejected" && <button className="lnk" onClick={() => void resolve("confirm")}>{t("knowledge.confirm")}</button>}
          {f.status === "rejected" && <button className="lnk" onClick={() => void resolve("confirm")}>{t("knowledge.restore")}</button>}
          <button className="lnk" onClick={() => setEdit(f.text)}>{t("knowledge.edit")}</button>
          {f.note && <button className="lnk" onClick={() => void drop()}>{t("common.delete")}</button>}
          {!f.note && f.status !== "rejected" && <button className="lnk" onClick={() => void resolve("reject")}>{t("knowledge.reject")}</button>}
        </span>
      </td>
    </tr>
  );
}

/** Своё знание: текст и к чему он относится. Честно говорим, что текст читает модель, а проверки чисел его не понимают. */
export function NoteForm({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const project = useStore((s) => s.project)!;
  const [text, setText] = useState("");
  const [table, setTable] = useState(""); // «источник|таблица»: имена таблиц у разных баз могут совпасть
  const [column, setColumn] = useState("");
  const [tables, setTables] = useState<TableInfo[]>([]);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  useDirty("note:new", t("close.dirty.noteNew"), text.trim() !== "");
  useEffect(() => {
    let dead = false;
    call("source.tables", { project: project.path }).then((l) => { if (!dead) setTables(l.filter((x) => x.selected)); }).catch(() => { if (!dead) setFailed(true); });
    return () => { dead = true; };
  }, [project.path]);
  const chosen = tables.find((x) => `${x.source}|${x.name}` === table);
  const save = async () => {
    setBusy(true);
    try {
      await call("knowledge.note", { project: project.path, text: text.trim(), ...(chosen ? { source: chosen.source, table: chosen.name, ...(column ? { column } : {}) } : {}) });
      toast(t("knowledge.saved"), "ok");
      onDone();
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <form className="nf" aria-label={t("knowledge.note.add")} onSubmit={(e) => { e.preventDefault(); if (text.trim()) void save(); }}
      onKeyDown={(e) => { if (e.key === "Escape" && !text.trim()) { e.stopPropagation(); onCancel(); } }}>
      <div className="fld">
        <label htmlFor="note-text">{t("knowledge.note.text")}</label>
        <textarea id="note-text" className="inp" autoFocus rows={3} maxLength={1000} placeholder={t("knowledge.note.example")} value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      <div className="row wrap" style={{ alignItems: "flex-end" }}>
        <div className="fld" style={{ width: 280 }}>
          <label htmlFor="note-table">{t("knowledge.note.where")}</label>
          <select id="note-table" className="inp" value={table} onChange={(e) => { setTable(e.target.value); setColumn(""); }}>
            <option value="">{t("knowledge.note.project")}</option>
            {tables.map((x) => <option key={`${x.source}|${x.name}`} value={`${x.source}|${x.name}`}>{srcName(x.source)}: {x.name}</option>)}
          </select>
        </div>
        {chosen && (
          <div className="fld" style={{ width: 220 }}>
            <label htmlFor="note-column">{t("knowledge.note.column")}</label>
            <select id="note-column" className="inp" value={column} onChange={(e) => setColumn(e.target.value)}>
              <option value="">{t("knowledge.note.wholeTable")}</option>
              {chosen.columns.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
            </select>
          </div>
        )}
        <button className="btn pri" type="submit" disabled={!text.trim() || busy}>{t("common.save")}</button>
        <button className="btn quiet" type="button" onClick={onCancel}>{t("common.cancel")}</button>
      </div>
      {failed && <p className="mut sm" role="status">{t("knowledge.note.noTables")}</p>}
      <p className="mut sm">{t("knowledge.note.honest")}</p>
    </form>
  );
}

/** Один вопрос за раз: варианты ответа, что изменит каждый (по данным), одна главная кнопка. */
function Quiz({ questions, onChanged }: { questions: HumanQuestion[]; onChanged: (affected: number) => void }) {
  const project = useStore((s) => s.project)!;
  const [i, setI] = useState(0);
  const q = questions[Math.min(i, questions.length - 1)]!;
  const [pick, setPick] = useState<string | null>(null);
  const [other, setOther] = useState(false);
  const [busy, setBusy] = useState(false);
  const [effect, setEffect] = useState<AnswerEffect | null>(null);
  useEffect(() => { setPick(null); setOther(false); }, [q.id]);
  useEffect(() => {
    let dead = false;
    setEffect(null);
    call("knowledge.effect", { project: project.path, question: q.id }).then((r) => { if (!dead) setEffect(r.effect ?? null); }).catch(() => {});
    return () => { dead = true; };
  }, [q.id, project.path]);
  const plain = q.options.filter((o) => !o.freeText);
  // какие столбики меняются при другом ответе; подпись «синие изменятся» нужна, только если меняется часть
  const changing = effect && effect.options[0] ? effect.options[0].points.map((_, k) => effect.options.some((x) => x.points[k]?.value !== effect.options[0]!.points[k]?.value)) : [];
  const mixed = changing.some(Boolean) && changing.some((c) => !c);
  const [head1, ...restQ] = q.text.split(/(?<=[.?!])\s+/);
  const hasFree = q.options.some((o) => o.freeText);
  const send = async () => {
    if (!pick) return;
    setBusy(true);
    try {
      const { affected, ...p } = await call("knowledge.answer", { project: project.path, question: q.id, option: pick });
      putProject(p);
      toast(t("knowledge.saved"), "ok");
      onChanged(affected);
    } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  const pickLabel = plain.find((o) => o.id === pick)?.label;
  return (
    <section className="qz" aria-label={q.text}>
      <div>
        <span className="mut row">
          {t("knowledge.qOf", { i: Math.min(i, questions.length - 1) + 1, n: questions.length })}
          {questions.length > 1 && (
            <>
              <button className="ib" aria-label={t("knowledge.prev")} disabled={i === 0} onClick={() => setI(i - 1)}><Icon n="chev" cls="flip" /></button>
              <button className="ib" aria-label={t("knowledge.next")} disabled={i >= questions.length - 1} onClick={() => setI(i + 1)}><Icon n="chev" /></button>
            </>
          )}
        </span>
        <h2>{head1}</h2>
        {restQ.length > 0 && <p style={{ marginBottom: 6 }}>{restQ.join(" ")}</p>}
        <p className="mut">{q.basis}</p>
      </div>
      <div>
        {other ? (
          <QuestionCard q={q} onChanged={(n) => { setOther(false); onChanged(n); }} />
        ) : (
          <>
            <div role="radiogroup" aria-label={q.text} onKeyDown={radioKeys}>
              {plain.map((o) => {
                const ef = effect?.options.find((x) => x.id === o.id);
                const vals = ef?.points.map((p) => Number(p.value.replace(/\s/g, "").replace(",", "."))) ?? [];
                const mx = Math.max(...vals.map((v) => Math.abs(v)), 1);
                // столбик выделен, если при другом ответе его значение иное: это и есть то, что изменит ответ
                const diff = (k: number) => !!effect && effect.options.some((x) => x.id !== o.id && x.points[k]?.value !== ef?.points[k]?.value);
                return (
                  <button key={o.id} className={`op ${ef && ef.points.length > 0 ? "" : "nb"}`} role="radio" aria-checked={pick === o.id} onClick={() => setPick(o.id)}>
                    <i />
                    <span><b style={{ fontWeight: 600 }}>{o.label}</b>{o.note && <><br /><span className="mut sm">{o.note}</span></>}</span>
                    {ef && ef.points.length > 0 ? (
                      <span aria-hidden="true"><span className="mb">{vals.map((v, k) => <i key={k} className={diff(k) ? "a" : ""} style={{ height: `${Math.max(3, (Math.abs(v) / mx) * 100)}%` }} title={`${ef.points[k]!.label}: ${ef.points[k]!.value}`} />)}</span></span>
                    ) : <span />}
                    <span className="e">{ef ? <b className="num">{ef.total}</b> : null}</span>
                  </button>
                );
              })}
            </div>
            {effect && <p className="mut sm" style={{ margin: "4px 0 0" }}>{t("knowledge.measure", { text: effect.measure })} {mixed && <span className="row" style={{ display: "inline-flex", gap: 6 }}><i className="d ok" style={{ background: "var(--s1)", color: "var(--s1)", borderRadius: 2 }} />{t("knowledge.changedBars")}</span>}</p>}
            <div className="row wrap" style={{ marginTop: 12 }}>
              <button className="btn pri" disabled={!pick || busy} onClick={() => void send()}>{pickLabel ? t("knowledge.answerWith", { label: pickLabel }) : t("knowledge.pick")}</button>
              {hasFree && <button className="btn quiet" onClick={() => setOther(true)}>{t("caveat.other")}</button>}
              <span className="grow" />
              {q.affects && <span className="mut sm">{t("q.affects", { text: q.affects })}</span>}
            </div>
          </>
        )}
      </div>
    </section>
  );
}

export function Knowledge() {
  const project = useStore((s) => s.project)!;
  const [data, setData] = useState<{ facts: Fact[]; questions: HumanQuestion[] } | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [affected, setAffected] = useState(0); // сколько шагов и плиток устарело после последнего ответа
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    call("knowledge.list", { project: project.path, search: search || undefined }).then((d) => { setData(d); setErr(null); }).catch((e) => setErr(toRpcError(e)));
  }, [project.path, search]);
  useEffect(() => { const id = setTimeout(load, search ? 250 : 0); return () => clearTimeout(id); }, [load]);
  useEffect(() => { if (data) load(); }, [project.questions]); // eslint-disable-line react-hooks/exhaustive-deps
  const head = (
    <div className="top">
      <h1>{t("knowledge.title")}</h1>
      <span className="mut">{t("knowledge.lead")}</span>
      <span className="grow" />
      <span className="row" style={{ position: "relative", width: 220 }}>
        <Icon n="find" />
        <input className="inp" style={{ minHeight: 28 }} type="search" aria-label={t("knowledge.search")} placeholder={t("knowledge.search")} value={search} onChange={(e) => setSearch(e.target.value)} />
      </span>
    </div>
  );
  if (err) return <>{head}<div className="bd"><ErrorBox error={err} onRetry={load} /></div></>;
  if (!data) return <>{head}<div className="bd"><Skeleton lines={5} /></div></>;
  const facts = data.facts.filter((f) => filter === "all" || (filter === "firm") === (f.status === "confirmed" || f.status === "verified"));
  const open = data.questions.filter((q) => !q.answer);
  const done = data.questions.filter((q) => q.answer);
  const refresh = () => { load(); void call("project.get", { project: project.path }).then(putProject); };
  return (
    <>
      {head}
      <div className="bd" style={{ padding: "20px 28px" }}>
        <RecalcOffer affected={affected} onDone={() => { setAffected(0); refresh(); }} />
        {open.length > 0 && <div style={{ marginTop: affected ? 12 : 0 }}><Quiz questions={open} onChanged={(n) => { setAffected(n); refresh(); }} /></div>}
        {done.length > 0 && (
          <details className="st qhist" style={{ marginBottom: 22 }}>
            <summary><Icon n="chev" /><span>{t("q.answered")} <span className="mut">{done.length}</span></span></summary>
            <div style={{ border: 0, margin: "6px 0 0", padding: 0 }}>
              <div className="two">{done.map((q) => <QuestionCard key={q.id} q={q} onChanged={(n) => { setAffected((prev) => Math.max(prev, n)); refresh(); }} />)}</div>
            </div>
          </details>
        )}
        <div className="row" style={{ marginBottom: 6 }}>
          <h2 className="t" style={{ margin: 0 }}>{t("knowledge.all")} <span className="mut">{data.facts.length}</span></h2>
          <span className="grow" />
          {!adding && <button className="btn" onClick={() => setAdding(true)}><Icon n="plus" />{t("knowledge.note.add")}</button>}
          <Seg<Filter> label={t("knowledge.filter")} value={filter} onChange={setFilter} options={[{ id: "all", label: t("knowledge.f.all") }, { id: "firm", label: t("knowledge.f.firm") }, { id: "assumed", label: t("knowledge.f.assumed") }]} />
        </div>
        {adding && <NoteForm onDone={() => { setAdding(false); refresh(); }} onCancel={() => setAdding(false)} />}
        {data.facts.length === 0 ? (
          <Empty title={t("knowledge.empty.title")} text={search ? t("knowledge.empty.search") : t("knowledge.empty.text")}>
            {!search && <button className="btn" onClick={() => go({ name: "sources" })}>{t("knowledge.empty.sources")}</button>}
            {!search && !adding && <button className="btn pri" onClick={() => setAdding(true)}><Icon n="plus" />{t("knowledge.note.add")}</button>}
          </Empty>
        ) : facts.length === 0 ? (
          <p className="mut" style={{ padding: "12px 0" }}>{filter === "assumed" ? t("knowledge.noAssumed") : t("knowledge.noFirm")}</p>
        ) : (
          <div className="scroll">
            <table aria-label={tp("knowledge.count", facts.length)}>
              <thead><tr><th>{t("knowledge.col.fact")}</th><th>{t("knowledge.col.where")}</th><th>{t("knowledge.col.basis")}</th><th>{t("knowledge.col.affects")}</th><th /></tr></thead>
              <tbody>{facts.map((f) => <FactRow key={f.id} f={f} project={project.path} onChange={refresh} />)}</tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

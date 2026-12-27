import { useEffect, useState } from "react";
import { call, toRpcError } from "../api/client";
import type { JournalTurn, RpcError, SentItem } from "../api/types";
import { getLang, t, tp } from "../i18n";
import { formatMoney, formatSeconds } from "../lib/format";
import { go } from "../store/actions";
import { useStore } from "../store/store";
import { Dot, Empty, ErrorBox, Skeleton, fmtTime } from "../ui/kit";
import { Frame } from "./Frame";

const PAGE = 30;
function Sent({ project, turn }: { project: string; turn: string }) {
  const [items, setItems] = useState<SentItem[] | null>(null);
  const [err, setErr] = useState<RpcError | null>(null);
  useEffect(() => { setItems(null); setErr(null); call("journal.sent", { project, turn }).then(setItems).catch((e) => setErr(toRpcError(e))); }, [project, turn]);
  if (err) return <ErrorBox error={err} />;
  if (!items) return <Skeleton lines={2} />;
  if (items.length === 0) return <p className="mut sm">{t("journal.sent.none")}</p>;
  return (
    <div>
      {items.map((s, i) => (
        <div key={i} className="send" style={{ marginBottom: 10 }}>
          <header>
            <span className="grow"><b style={{ fontWeight: 500 }}>{fmtTime(s.at)}</b><br /><span className="mut sm">{s.model} · {t(`level.${s.level}.short` as never)} · {tp("chat.usage.tokens", s.tokens)}</span></span>
          </header>
          <pre className="code" style={{ margin: 0, borderRadius: 0 }}>{s.content}</pre>
        </div>
      ))}
    </div>
  );
}

export function Journal() {
  const project = useStore((s) => s.project)!;
  const spent = useStore((s) => s.info?.model.monthSpent ?? "0");
  const limit = useStore((s) => s.info?.model.monthLimit ?? "0");
  const lang = getLang();
  const [turns, setTurns] = useState<JournalTurn[] | null>(null);
  const [total, setTotal] = useState(0);
  const [err, setErr] = useState<RpcError | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const load = (offset: number) =>
    call("journal.list", { project: project.path, offset, limit: PAGE }).then((r) => { setTurns((cur) => (offset === 0 ? r.turns : [...(cur ?? []), ...r.turns])); setTotal(r.total); }).catch((e) => setErr(toRpcError(e)));
  useEffect(() => { void load(0); }, [project.path]); // eslint-disable-line react-hooks/exhaustive-deps
  const pct = Math.min(100, (Number(spent) / (Number(limit) || 1)) * 100);
  const head = (
    <div className="top">
      <h1>{t("journal.title")}</h1>
      <span className="mut">{t("journal.lead")}</span>
      <span className="grow" />
      <b className="num" style={{ fontWeight: 600 }}>{t("journal.spent", { spent: formatMoney(spent, lang), limit: formatMoney(limit, lang) })}</b>
      <span className="track" style={{ width: 100 }} role="progressbar" aria-valuenow={Math.round(pct)} aria-label={t("settings.spent")}><i style={{ width: `${pct}%`, minWidth: 6, background: pct > 80 ? "var(--neg)" : undefined }} /></span>
    </div>
  );
  if (err) return <>{head}<div className="bd"><ErrorBox error={err} onRetry={() => { setErr(null); void load(0); }} /></div></>;
  if (!turns) return <>{head}<div className="bd"><Skeleton lines={5} /></div></>;
  const sel = turns.find((x) => x.id === open) ?? turns[0];
  const queries = turns.reduce((n, x) => n + x.queries, 0);
  const dotOf = (s: JournalTurn["status"]) => (s === "answered" ? "clean" : s === "declined" || s === "error" ? "blocked" : "warning") as "clean" | "blocked" | "warning";
  return (
    <Frame head={head} asideKey="jour" aside={sel ? (
      <>
        <h2 className="t">{t("journal.sent.title")}</h2>
        <p className="mut sm" style={{ marginBottom: 12 }}>{sel.sentSummary}</p>
        {project.dashboards.some((d) => d.id === sel.dashboardId) && <p style={{ marginBottom: 12 }}><button className="lnk" onClick={() => go({ name: "dashboard", id: sel.dashboardId! })}>{t("journal.toDash")}</button></p>}
        <Sent project={project.path} turn={sel.id} />
      </>
    ) : null}>
      <div>
        {turns.length === 0 ? <Empty title={t("journal.empty.title")} text={t("journal.empty.text")} /> : (
          <>
            <p className="mut sm" style={{ marginBottom: 8 }}>{t("journal.summary", { q: tp("journal.questions", total), r: tp("journal.queries", queries), spent: formatMoney(spent, lang), limit: formatMoney(limit, lang) })}</p>
            <table>
              <thead><tr><th>{t("journal.col.q")}</th><th>{t("journal.col.when")}</th><th className="e">{t("journal.col.queries")}</th><th className="e">{t("journal.col.time")}</th><th className="e">{t("journal.col.cost")}</th></tr></thead>
              <tbody>
                {turns.map((x) => (
                  <tr key={x.id} className={`h ${sel?.id === x.id ? "on" : ""}`} onClick={() => setOpen(x.id)}>
                    <td style={{ maxWidth: 360, overflow: "hidden", textOverflow: "ellipsis" }}>
                      <button className="row" aria-pressed={sel?.id === x.id} onClick={() => setOpen(x.id)} style={{ maxWidth: "100%" }}><Dot state={dotOf(x.status)} label={t(`turn.${x.status}` as never)} /><b style={{ fontWeight: 500, overflow: "hidden", textOverflow: "ellipsis" }}>{x.text}</b></button>
                    </td>
                    <td className="mut">{fmtTime(x.startedAt)}</td>
                    <td className="e">{x.queries}</td>
                    <td className="e mut">{formatSeconds(x.usage.seconds, lang)}</td>
                    <td className="e num">{formatMoney(x.usage.money, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        {turns.length < total && <p className="mt"><button className="btn" onClick={() => void load(turns.length)}>{t("journal.more")}</button></p>}
      </div>
    </Frame>
  );
}

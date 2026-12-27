// Маленький разборщик Markdown для инструкции: заголовки, абзацы, списки, таблицы, код, цитаты, картинки, ссылки.
// Ничего не вставляет как HTML. Ссылки наружу не открываются сами: щелчок копирует адрес.
import { Fragment, type ReactNode } from "react";

export interface MdOptions { image?: (src: string) => string | undefined; link?: (href: string) => void }
export const slug = (s: string): string => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "");

/** Заголовки второго уровня для оглавления. */
export function headings(md: string): { id: string; text: string }[] {
  const out: { id: string; text: string }[] = [];
  let code = false;
  for (const l of md.split(/\r?\n/)) {
    if (/^```/.test(l)) code = !code;
    const m = !code && /^##\s+(.*)$/.exec(l);
    if (m) out.push({ id: slug(m[1]!), text: m[1]!.replace(/[*`]/g, "") });
  }
  return out;
}

function inline(s: string, o: MdOptions, key = ""): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(`[^`]+`)|(!\[([^\]]*)\]\(([^)]+)\))|(\[([^\]]+)\]\(([^)]+)\))|(\*\*([^*]+)\*\*)|(\*([^*\s][^*]*)\*)/g;
  let last = 0, i = 0, m: RegExpExecArray | null;
  while ((m = re.exec(s)) !== null) {
    const mm = m;
    if (m.index > last) out.push(s.slice(last, m.index));
    const k = `${key}${i++}`;
    if (m[1]) out.push(<code key={k}>{m[1].slice(1, -1)}</code>);
    else if (m[2]) { const src = o.image?.(m[4]!); out.push(src ? <img key={k} src={src} alt={m[3]} style={{ maxWidth: "100%", borderRadius: 8 }} /> : <em key={k} className="mut">{m[3]}</em>); }
    else if (m[5]) out.push(<button key={k} className="lnk" title={m[7]} onClick={() => o.link?.(mm[7]!)}>{m[6]}</button>);
    else if (m[8]) out.push(<b key={k}>{m[9]}</b>);
    else if (m[10]) out.push(<i key={k}>{m[11]}</i>);
    last = m.index + m[0].length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

export function Markdown({ text, ...o }: { text: string } & MdOptions): ReactNode {
  const lines = text.split(/\r?\n/);
  const out: ReactNode[] = [];
  let i = 0, n = 0;
  const cells = (l: string) => l.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map((c) => c.trim());
  while (i < lines.length) {
    const l = lines[i]!;
    const key = `b${n++}`;
    if (!l.trim()) { i++; continue; }
    const f = /^```/.exec(l);
    if (f) { const buf: string[] = []; i++; while (i < lines.length && !/^```/.test(lines[i]!)) buf.push(lines[i++]!); i++; out.push(<pre key={key} className="code">{buf.join("\n")}</pre>); continue; }
    const h = /^(#{1,4})\s+(.*)$/.exec(l);
    if (h) { const Tag = `h${h[1]!.length}` as "h1"; out.push(<Tag key={key} id={slug(h[2]!)} className="gh">{inline(h[2]!, o, key)}</Tag>); i++; continue; }
    if (/^(-{3,}|\*{3,})\s*$/.test(l)) { out.push(<hr key={key} />); i++; continue; }
    if (/^\s*\|/.test(l) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] ?? "")) {
      const head = cells(l); i += 2; const rows: string[][] = [];
      while (i < lines.length && /^\s*\|/.test(lines[i]!)) rows.push(cells(lines[i++]!));
      out.push(<div key={key} className="scroll"><table><thead><tr>{head.map((c, k) => <th key={k}>{inline(c, o, `${key}h${k}`)}</th>)}</tr></thead><tbody>{rows.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j} style={{ whiteSpace: "normal" }}>{inline(c, o, `${key}${k}${j}`)}</td>)}</tr>)}</tbody></table></div>); continue;
    }
    if (/^>\s?/.test(l)) { const buf: string[] = []; while (i < lines.length && /^>\s?/.test(lines[i]!)) buf.push(lines[i++]!.replace(/^>\s?/, "")); out.push(<blockquote key={key} className="note not_checked"><p>{inline(buf.join(" "), o, key)}</p></blockquote>); continue; }
    const li = /^(\s*)([-*]|\d+[.)])\s+(.*)$/.exec(l);
    if (li) {
      const ordered = /\d/.test(li[2]!);
      const items: ReactNode[][] = [];
      while (i < lines.length) {
        const m = /^(\s*)([-*]|\d+[.)])\s+(.*)$/.exec(lines[i]!);
        if (m) { items.push([<Fragment key="t">{inline(m[3]!, o, `${key}${items.length}`)}</Fragment>]); i++; continue; }
        // продолжение пункта: отступ или пустая строка перед отступом
        if (/^\s{2,}\S/.test(lines[i]!) && items.length) { items[items.length - 1]!.push(<div key={`c${i}`} style={{ marginTop: 4 }}>{inline(lines[i]!.trim(), o, `${key}c${i}`)}</div>); i++; continue; }
        if (!lines[i]!.trim() && /^\s{2,}\S|^(\s*)([-*]|\d+[.)])\s/.test(lines[i + 1] ?? "")) { i++; continue; }
        break;
      }
      const Tag = ordered ? "ol" : "ul";
      out.push(<Tag key={key} className="gl" style={{ listStyle: ordered ? "decimal" : "disc", paddingLeft: 22, margin: "6px 0" }}>{items.map((it, k) => <li key={k} style={{ margin: "3px 0" }}>{it}</li>)}</Tag>); continue;
    }
    const buf: string[] = [];
    while (i < lines.length && lines[i]!.trim() && !/^(#{1,4}\s|```|>\s?|\s*\||(\s*)([-*]|\d+[.)])\s)/.test(lines[i]!)) buf.push(lines[i++]!);
    if (!buf.length) { buf.push(lines[i++]!); }
    out.push(<p key={key} style={{ margin: "6px 0" }}>{inline(buf.join(" "), o, key)}</p>);
  }
  return <>{out}</>;
}

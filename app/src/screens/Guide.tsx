import { useMemo, useState } from "react";
import pgEn from "../guide/connect-postgres.en.md?raw";
import pgRu from "../guide/connect-postgres.ru.md?raw";
import en from "../guide/en.md?raw";
import ru from "../guide/ru.md?raw";
import { getLang, t } from "../i18n";
import { Markdown, headings } from "../lib/markdown";
import { toast } from "../store/actions";

const imgs = import.meta.glob("../guide/img/**/*.{png,jpg,svg}", { eager: true, query: "?url", import: "default" }) as Record<string, string>;

const scripts = import.meta.glob("../guide/sql/*.sql", { eager: true, query: "?raw", import: "default" }) as Record<string, string>;
const ORDER = ["create_role.sql", "check_role.sql", "drop_role.sql"];

/** Инструкция внутри программы: текст из docs/guide собран в окно при сборке (npm run guide), сеть не нужна. */
export function Guide() {
  const lang = getLang();
  const [admin, setAdmin] = useState(false); // вторая страница: подключение базы, для администратора
  const text = admin ? (lang === "ru" ? pgRu : pgEn) : lang === "ru" ? ru : en;
  const toc = useMemo(() => headings(text), [text]);
  const body = text.replace(/^#\s.*\r?\n/, "");
  const title = /^#\s+(.*)$/m.exec(text)?.[1] ?? t("guide.title");
  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ block: "start", behavior: "smooth" });
  return (
    <>
      <div className="top">{admin && <button className="btn quiet" onClick={() => setAdmin(false)}>{t("guide.back")}</button>}<h1>{title}</h1><span className="mut">{t("guide.offline")}</span></div>
      <div className="cols" style={{ gridTemplateColumns: "minmax(170px,260px) minmax(0,1fr)" }}>
        <nav className="sn" aria-label={t("guide.contents")}>
          {[...toc, ...(admin ? ORDER.map((f) => ({ id: f, text: f })) : [])].map((h) => <button key={h.id} onClick={() => go(h.id)}><span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{h.text}</span></button>)}
        </nav>
        <article className="guide" key={admin ? "pg" : "main"} style={{ padding: "24px 36px" }}>
          <div style={{ maxWidth: 760 }}>
            <Markdown text={body}
              image={(src) => imgs[`../guide/${src.replace(/^\.?\//, "")}`]}
              link={(href) => {
                if (href.startsWith("#")) go(href.slice(1));
                else if (/^connect-postgres\./.test(href)) setAdmin(true);
                else { void navigator.clipboard?.writeText(href); toast(t("guide.link", { url: href })); }
              }} />
            {admin && ORDER.map((f) => {
              const sql = scripts[`../guide/sql/${f}`] ?? "";
              return (
                <section key={f}>
                  <div className="row" style={{ marginTop: 24 }}><h2 id={f} className="gh grow">{f}</h2><button className="btn" onClick={() => { void navigator.clipboard?.writeText(sql); toast(t("guide.copied", { name: f })); }}>{t("guide.copy")}</button></div>
                  <pre className="code" style={{ maxHeight: 320, overflow: "auto" }}>{sql}</pre>
                </section>
              );
            })}
          </div>
        </article>
      </div>
    </>
  );
}

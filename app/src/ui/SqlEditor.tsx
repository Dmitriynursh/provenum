import { type Completion, type CompletionContext, autocompletion, closeBrackets, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { PostgreSQL, sql } from "@codemirror/lang-sql";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, MatchDecorator, ViewPlugin, type ViewUpdate, keymap, lineNumbers, placeholder as cmPlaceholder } from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { useEffect, useRef } from "react";
import { t } from "../i18n";
import { formatSql } from "../lib/sqlFormat";

const hl = HighlightStyle.define([
  { tag: [tags.keyword, tags.operatorKeyword], color: "var(--acc)" },
  { tag: [tags.string, tags.special(tags.string)], color: "var(--ok)" },
  { tag: [tags.number, tags.bool, tags.null], color: "var(--warn)" },
  { tag: [tags.lineComment, tags.blockComment], color: "var(--mut)", fontStyle: "italic" },
  { tag: tags.typeName, color: "var(--ink)" },
]);

const paramDeco = new MatchDecorator({ regexp: /\{\{[^{}]*\}\}/g, decoration: Decoration.mark({ class: "cm-par" }) });
const paramPlugin = ViewPlugin.fromClass(class {
  decorations: DecorationSet;
  constructor(view: EditorView) { this.decorations = paramDeco.createDeco(view); }
  update(u: ViewUpdate) { this.decorations = paramDeco.updateDeco(u, this.decorations); }
}, { decorations: (v) => v.decorations });

export interface SchemaTable { name: string; columns: string[] }

// Частые слова SQL: только они, после таблиц и колонок проекта. Служебных слов диалекта (вроде DLPREVIOUSCOPY) не предлагаем.
const KEYWORDS = ["SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "JOIN", "LEFT JOIN", "INNER JOIN", "ON", "USING", "AS", "AND", "OR", "NOT", "IN", "BETWEEN", "LIKE", "IS NULL", "IS NOT NULL", "DISTINCT", "CASE", "WHEN", "THEN", "ELSE", "END", "UNION ALL", "WITH", "DESC", "ASC", "COUNT", "SUM", "AVG", "MIN", "MAX", "date_trunc", "coalesce", "cast", "extract", "round"];

/** Подсказки: таблицы и колонки проекта, затем частые слова. После «таблица.» только её колонки. */
function completeSql(schema: SchemaTable[]) {
  return (ctx: CompletionContext) => {
    const w = ctx.matchBefore(/[\p{L}\p{N}_."]*/u);
    if (!w || (w.from === w.to && !ctx.explicit)) return null;
    const text = w.text.replace(/"/g, "");
    const dot = text.lastIndexOf(".");
    const options: Completion[] = [];
    if (dot >= 0) {
      const prefix = text.slice(0, dot).toLowerCase();
      const tb = schema.filter((s) => s.name.toLowerCase() === prefix || s.name.toLowerCase().endsWith(`.${prefix}`));
      const cols = (tb.length ? tb : schema.filter(() => !prefix.includes("."))).flatMap((s) => s.columns.map((c) => ({ c, s })));
      if (tb.length) return { from: w.from + w.text.lastIndexOf(".") + 1, options: cols.map(({ c, s }) => ({ label: c, type: "property", detail: s.name, boost: 5 })), validFor: /^[\p{L}\p{N}_]*$/u };
      // «схема.»: предлагаем таблицы этой схемы
      const inSchema = schema.filter((s) => s.name.toLowerCase().startsWith(`${prefix}.`));
      if (inSchema.length) return { from: w.from + w.text.lastIndexOf(".") + 1, options: inSchema.map((s) => ({ label: s.name.slice(prefix.length + 1), type: "class", detail: s.name, boost: 10 })), validFor: /^[\p{L}\p{N}_]*$/u };
      return null;
    }
    for (const s of schema) options.push({ label: s.name, type: "class", boost: 10 });
    const seen = new Set<string>();
    for (const s of schema) for (const c of s.columns) if (!seen.has(c)) { seen.add(c); options.push({ label: c, type: "property", detail: s.name, boost: 5 }); }
    for (const k of KEYWORDS) options.push({ label: k, type: "keyword", boost: -5 });
    return { from: w.from, options, validFor: /^[\p{L}\p{N}_]*$/u };
  };
}

export function SqlEditor({ value, onChange, readOnly, schema, errorPos, onRun, ariaLabel, minRows = 6, placeholder, autoFocus, onBlur }: {
  value: string; onChange?: (v: string) => void; readOnly?: boolean; schema: SchemaTable[]; errorPos?: number | null;
  onRun?: (selection: string | null) => void; ariaLabel?: string; minRows?: number; placeholder?: string; autoFocus?: boolean; onBlur?: (next: Element | null) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const dyn = useRef(new Compartment());
  const cb = useRef({ onChange, onRun, onBlur, schema });
  cb.current = { onChange, onRun, onBlur, schema };

  const dynamic = () => {
    const sch: Record<string, string[]> = {};
    for (const s of schema) sch[s.name] = s.columns;
    const ext = [
      sql({ dialect: PostgreSQL, schema: sch, upperCaseKeywords: true }),
      EditorState.readOnly.of(!!readOnly), EditorView.editable.of(!readOnly),
    ];
    if (errorPos != null && errorPos >= 0 && errorPos < value.length) {
      const end = Math.min(value.length, errorPos + Math.max(1, (/^\S+/.exec(value.slice(errorPos))?.[0] ?? " ").length));
      ext.push(EditorView.decorations.of(Decoration.set([Decoration.mark({ class: "cm-errspot" }).range(errorPos, end)])));
    }
    return ext;
  };

  useEffect(() => {
    const run = (v: EditorView) => {
      const sel = v.state.selection.main;
      cb.current.onRun?.(sel.empty ? null : v.state.sliceDoc(sel.from, sel.to));
      return true;
    };
    const v = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(), history(), closeBrackets(), search({ top: true }), highlightSelectionMatches(), syntaxHighlighting(hl), paramPlugin,
          autocompletion({ activateOnTyping: true, override: [(c) => completeSql(cb.current.schema)(c)] }),
          EditorView.lineWrapping,
          ...(placeholder ? [cmPlaceholder(placeholder)] : []),
          EditorView.domEventHandlers({ blur: (e) => { cb.current.onBlur?.((e as FocusEvent).relatedTarget as Element | null); } }),
          keymap.of([
            { key: "Mod-Enter", run },
            { key: "Mod-Shift-f", run: (e) => { e.dispatch({ changes: { from: 0, to: e.state.doc.length, insert: formatSql(e.state.doc.toString()) } }); return true; } },
            ...completionKeymap, ...searchKeymap, ...historyKeymap, ...defaultKeymap,
          ]),
          EditorView.contentAttributes.of({ "aria-label": ariaLabel ?? t("editor.label"), "aria-multiline": "true" }),
          EditorView.updateListener.of((u) => { if (u.docChanged) cb.current.onChange?.(u.state.doc.toString()); }),
          EditorView.theme({ ".cm-content": { minHeight: `${minRows * 21.5}px` } }),
          dyn.current.of(dynamic()),
        ],
      }),
    });
    view.current = v;
    if (autoFocus) setTimeout(() => v.focus(), 0);
    return () => v.destroy();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const v = view.current;
    if (!v) return;
    if (v.state.doc.toString() !== value) v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: value } });
  }, [value]);
  useEffect(() => {
    view.current?.dispatch({ effects: dyn.current.reconfigure(dynamic()) });
  }, [readOnly, errorPos, JSON.stringify(schema)]); // eslint-disable-line react-hooks/exhaustive-deps

  return <div ref={host} />;
}

export function formatInto(sqlText: string): string {
  return formatSql(sqlText);
}

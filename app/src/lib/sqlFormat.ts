// Простое форматирование SQL: ключевые слова заглавными, основные части с новой строки. Строки и {{параметры}} не трогаем.
const KW = ["SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "FULL JOIN", "JOIN", "ON", "USING", "AND", "OR", "AS", "WITH", "UNION ALL", "UNION", "IS NULL", "IS NOT NULL", "NOT", "IN", "BETWEEN", "LIKE", "DISTINCT", "CASE", "WHEN", "THEN", "ELSE", "END", "DESC", "ASC"];
const BREAK = ["FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "FULL JOIN", "JOIN", "UNION ALL", "UNION"];

export function formatSql(sql: string): string {
  // защищаем строки и параметры
  const keep: string[] = [];
  let s = sql.replace(/'(?:[^']|'')*'|"[^"]*"|\{\{[^}]*\}\}|--[^\n]*/g, (m) => {
    keep.push(m);
    return `\u0001${keep.length - 1}\u0001`;
  });
  s = s.replace(/\s+/g, " ").trim();
  for (const k of [...KW].sort((a, b) => b.length - a.length)) {
    s = s.replace(new RegExp(`\\b${k.replace(" ", "\\s+")}\\b`, "gi"), k);
  }
  for (const k of BREAK) s = s.replace(new RegExp(`\\s*\\b${k.replace(" ", "\\s+")}\\b`, "g"), `\n${k}`);
  s = s.replace(/\s+(AND|OR)\s/g, "\n  $1 ").replace(/^\n/, "");
  s = s.replace(/\u0001(\d+)\u0001/g, (_m, i) => keep[Number(i)]!);
  return s;
}

/** Запрос в редакторе отличается от сохранённого? Пробелы по краям не в счёт: служба хранит запрос без них, и «Выполнить» не должно зря вызывать step.save. */
export const sqlChanged = (draft: string, saved: string | null | undefined): boolean => draft.trim() !== (saved ?? "").trim();

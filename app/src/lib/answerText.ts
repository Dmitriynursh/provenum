// Ответ обычным текстом для буфера обмена: на месте ссылок стоят числа с единицами.
import type { Turn } from "../api/types";
import { t } from "../i18n";
import { fmtValue } from "../ui/kit";

export function answerText(a: NonNullable<Turn["answer"]>): string {
  const body = a.text.replace(/\{\{\s*([\p{L}_][\p{L}\p{N}_]*)\s*\}\}/gu, (_m, name: string) => {
    const r = a.refs[name];
    if (!r) return t("ref.missing");
    const f = fmtValue(r.value ?? null, r.unit, r.display ?? "");
    return r.value != null ? f.full : r.display ?? "";
  });
  return [body, ...a.assumptions.map((x) => `${t("chat.assumption")} ${x}`), ...(a.notDone.length ? [`${t("chat.notDone")} ${a.notDone.join(" ")}`] : [])].join("\n\n");
}

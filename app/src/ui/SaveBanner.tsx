import { useState, useSyncExternalStore } from "react";
import { t } from "../i18n";
import { handleError, toast } from "../store/actions";
import { isBlocking, saves } from "../lib/queue";
import { Icon } from "./kit";

/** Несохранённые части (запросы, параметры) одного анализа или дашборда в виде списка для человека. */
export function useSaveFailures(key: string) {
  useSyncExternalStore(saves.subscribe, saves.version);
  return saves.failures(key, isBlocking);
}

/** Что не сохранилось, и кнопка «Сохранить ещё раз»: без неё человек застрял бы с запрещённым расчётом. */
export function SaveBanner({ saveKey }: { saveKey: string }) {
  const fails = useSaveFailures(saveKey);
  const [busy, setBusy] = useState(false);
  if (fails.length === 0) return null;
  const retry = async () => {
    setBusy(true);
    try { if (await saves.retry(saveKey, isBlocking)) toast(t("save.retried"), "ok"); } catch (e) { handleError(e); } finally { setBusy(false); }
  };
  return (
    <div className="note blocked" role="alert" style={{ marginBottom: 12 }}>
      <Icon n="blocked" />
      <div className="grow">
        <p>{t("save.notSaved", { what: fails.map((f) => f.label).join(", ") })}</p>
        <p className="mt"><button className="btn" disabled={busy} onClick={() => void retry()}>{busy ? t("common.wait") : t("save.again")}</button></p>
      </div>
    </div>
  );
}

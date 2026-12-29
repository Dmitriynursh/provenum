// Горячие клавиши: один список для экрана настроек и инструкции.
import type { Key } from "../i18n";
export const KEYS: { keys: string; what: Key }[] = [
  { keys: "Ctrl K", what: "key.find" }, { keys: "Ctrl N", what: "key.new" }, { keys: "Ctrl Tab", what: "key.tabNext" }, { keys: "Ctrl Shift Tab", what: "key.tabPrev" }, { keys: "Ctrl W", what: "key.tabClose" },
  { keys: "Ctrl B", what: "key.left" }, { keys: "Ctrl Alt B", what: "key.right" }, { keys: "Ctrl J", what: "key.talk" },
  { keys: "Enter", what: "key.send" }, { keys: "Shift Enter", what: "key.line" }, { keys: "/", what: "key.slash" }, { keys: "@", what: "key.at" },
  { keys: "Ctrl Z", what: "key.undo" }, { keys: "Ctrl Y", what: "key.redo" }, { keys: "Ctrl +  Ctrl −  Ctrl 0", what: "key.zoom" }, { keys: "Esc", what: "key.esc" }, { keys: "Ctrl /", what: "key.keys" },
];

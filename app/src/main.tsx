import { canCloseWindow } from "./store/actions";
import "@fontsource-variable/onest/wght.css";
import "@fontsource/jetbrains-mono/cyrillic-400.css";
import "@fontsource/jetbrains-mono/cyrillic-500.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "./styles.css";
import { createRoot } from "react-dom/client";
import { StrictMode } from "react";
import { App } from "./App";
import { Boundary } from "./ui/Boundary";
import { setLang } from "./i18n";
import { installClientDiag } from "./lib/diag";

installClientDiag();
setLang(navigator.language.toLowerCase().startsWith("ru") ? "ru" : "en");
createRoot(document.getElementById("root")!).render(<StrictMode><Boundary kind="app"><App /></Boundary></StrictMode>);

// Для оболочки: перед закрытием окна спросить у окна, нет ли несохранённого. Оболочка об очереди сохранений ничего не знает.
(window as unknown as { __provenumCanClose?: () => boolean }).__provenumCanClose = canCloseWindow;

import { Component, type ErrorInfo, type ReactNode } from "react";
import { t } from "../i18n";
import { reportClient, errorClass } from "../lib/diag";
import { forceGo } from "../store/actions";
import { getState } from "../store/store";
import { Dialog, Icon } from "./kit";

/** Что защищает рамка: экран, часть окна (панель), открытое диалоговое окно или всё окно программы. */
export type BoundaryKind = "screen" | "panel" | "dialog" | "app";

interface Props {
  kind: BoundaryKind;
  children: ReactNode;
  /** Сменился ключ (другой экран, другой источник) — рамка снова пробует нарисовать содержимое. */
  resetKey?: string | number;
  /** «Закрыть» у панели и диалога: убрать то, что упало. */
  onClose?: () => void;
}
interface State { error: Error | null }

/** Только имя и сообщение ошибки, без стека и данных: подробности под раскрывающейся строкой и в журнал. */
export function errorSummary(e: unknown): string {
  const err = e instanceof Error ? e : new Error(typeof e === "string" ? e : "Error");
  return `${err.name}: ${err.message}`.replace(/\s+/g, " ").slice(0, 300);
}

/**
 * Защита от падения. Ошибка рисования не должна гасить окно: экран заменяется сообщением, меню остаётся рабочим.
 * Одна рамка на экран, ещё по рамке на каждую панель и диалог, внешняя — на всё приложение.
 */
export class Boundary extends Component<Props, State> {
  state: State = { error: null };
  static getDerivedStateFromError(error: Error): State { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo): void {
    // в журнал окна идут имя и сообщение ошибки и имя места, данных проекта там нет
    const where = (info.componentStack ?? "").trim().split("\n")[0]?.trim() ?? "";
    console.error(`[ui] ${this.props.kind}: ${errorSummary(error)} ${where}`.trim());
    // в журнал программы уходит только класс ошибки и место: имя части окна и компонент, текст ошибки не уходит
    reportClient("screen", errorClass(error), `${this.props.kind}:${/at\s+([\w$]+)/.exec(where)?.[1] ?? "unknown"}`);
  }
  componentDidUpdate(prev: Props): void {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null });
  }
  private retry = (): void => this.setState({ error: null });
  private home = (): void => {
    this.setState({ error: null });
    forceGo(getState().project ? { name: "home" } : { name: "start" });
  };
  private close = (): void => { this.props.onClose?.(); this.setState({ error: null }); };

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    const { kind } = this.props;
    const details = (
      <details className="st" style={{ marginTop: 8 }}>
        <summary><Icon n="chev" /><span>{t("crash.details")}</span></summary>
        <p className="mut sm mono" style={{ margin: "4px 0 0 8px", overflowWrap: "anywhere" }}>{errorSummary(error)}</p>
      </details>
    );
    if (kind === "app") {
      return (
        <div className="fullscreen" role="alert" style={{ padding: 32 }}>
          <div>
            <h1>{t("crash.app.title")}</h1>
            <p className="mut" style={{ margin: "8px 0 14px" }}>{t("crash.app.text")}</p>
            <p className="row wrap"><button className="btn pri" onClick={() => location.reload()}>{t("crash.reload")}</button></p>
            {details}
          </div>
        </div>
      );
    }
    if (kind === "dialog") {
      return (
        <Dialog title={t("crash.panel")} onClose={this.close} footer={<><button className="btn" onClick={this.retry}>{t("crash.retry")}</button><button className="btn pri" onClick={this.close}>{t("common.close")}</button></>}>
          <p>{t("crash.text")}</p>
          {details}
        </Dialog>
      );
    }
    const box = (
      <div className="err" role="alert" data-crash={kind}>
        <b>{kind === "screen" ? t("crash.title") : t("crash.panel")}</b>
        <p className="sm">{t("crash.text")}</p>
        <p className="row wrap">
          <button className="btn" onClick={this.retry}>{t("crash.retry")}</button>
          {kind === "screen" && <button className="btn" onClick={this.home}>{t("crash.home")}</button>}
          {kind === "panel" && this.props.onClose && <button className="btn" onClick={this.close}>{t("common.close")}</button>}
        </p>
        {details}
      </div>
    );
    return kind === "screen" ? <div className="bd">{box}</div> : box;
  }
}

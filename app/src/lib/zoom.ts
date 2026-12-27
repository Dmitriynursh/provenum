// Масштаб всего окна: его меняет оболочка, как в браузере, поэтому щелчки, холсты и панели считаются в тех же точках.
export async function setZoom(percent: number): Promise<void> {
  if (!("__TAURI_INTERNALS__" in window)) return;
  try {
    const { getCurrentWebview } = await import("@tauri-apps/api/webview");
    await getCurrentWebview().setZoom(percent / 100);
  } catch { /* масштаб не поменялся: окно остаётся в прежнем виде */ }
}

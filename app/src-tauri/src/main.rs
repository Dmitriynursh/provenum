#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod core;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, State, WindowEvent};
use tauri_plugin_dialog::DialogExt;

/// Единственный путь окна к ядру.
#[tauri::command]
async fn rpc(core: State<'_, core::Core>, method: String, params: Value) -> Result<Value, Value> {
    core.call(method, params).await
}

#[tauri::command]
async fn core_restart(app: AppHandle) -> Result<(), Value> {
    tauri::async_runtime::spawn_blocking(move || app.state::<core::Core>().restart(&app))
        .await
        .unwrap_or_else(|e| Err(e.to_string()))
        .map_err(|m| json!({ "code": "core_start", "message": m }))
}

/// Размер окна по месту на экране без панели задач. При масштабе 125 % окно 1440×900 не помещалось на экране 1920×1080:
/// низ с кнопкой «Настройки» уходил за край.
fn fit(size: (f64, f64), min: (f64, f64), area: (f64, f64)) -> ((f64, f64), (f64, f64)) {
    let min = (min.0.min(area.0), min.1.min(area.1));
    ((size.0.min(area.0).max(min.0), size.1.min(area.1).max(min.1)), min)
}

fn fit_window(app: &tauri::App) -> tauri::Result<()> {
    let Some(window) = app.get_webview_window("main") else { return Ok(()) };
    let Some(monitor) = window.current_monitor()?.or(window.primary_monitor()?) else { return Ok(()) };
    let (area, scale) = (*monitor.work_area(), monitor.scale_factor());
    let room = (f64::from(area.size.width) / scale, f64::from(area.size.height) / scale);
    let (size, min) = fit((1440.0, 900.0), (1024.0, 680.0), room);
    window.set_min_size(Some(LogicalSize::new(min.0, min.1)))?;
    window.set_size(LogicalSize::new(size.0, size.1))?;
    let left = area.position.x + ((f64::from(area.size.width) - size.0 * scale) / 2.0).max(0.0) as i32;
    let top = area.position.y + ((f64::from(area.size.height) - size.1 * scale) / 2.0).max(0.0) as i32;
    window.set_position(PhysicalPosition::new(left, top))
}

/// Закрытие: сначала спрашиваем окно, нет ли несохранённого, потом ждём ядро.
#[derive(Default)]
struct Closing {
    /// Окно ещё не ответило на вопрос о закрытии.
    asked: Mutex<Option<Instant>>,
    started: AtomicBool,
    /// Пока ядро прибирало за собой, программу запустили снова.
    again: AtomicBool,
}

/// Окно не отвечает дольше этого: второе нажатие «Закрыть» закрывает без вопроса.
const SILENT: Duration = Duration::from_secs(3);

fn ask_close(app: &AppHandle) {
    let closing = app.state::<Closing>();
    let mut asked = closing.asked.lock().unwrap();
    if asked.is_some_and(|t| t.elapsed() > SILENT) {
        drop(asked);
        return finish(app);
    }
    asked.get_or_insert_with(Instant::now);
    let _ = app.emit("close-requested", ());
}

#[tauri::command]
fn close_answer(app: AppHandle, answer: String) {
    *app.state::<Closing>().asked.lock().unwrap() = None;
    if answer == "close" {
        finish(&app);
    }
}

fn finish(app: &AppHandle) {
    if app.state::<Closing>().started.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.hide();
    }
    let app = app.clone();
    std::thread::spawn(move || {
        app.state::<core::Core>().stop(Duration::from_secs(25));
        if app.state::<Closing>().again.load(Ordering::SeqCst) {
            tauri_plugin_single_instance::destroy(&app);
            app.restart();
        }
        app.exit(0);
    });
}

/// Окно не видит диск: путь появляется, только если человек выбрал его сам.
#[tauri::command]
async fn pick_files(app: AppHandle, kind: String, multiple: bool) -> Vec<String> {
    let mut dialog = app.dialog().file();
    if kind == "folder" {
        return dialog
            .blocking_pick_folder()
            .map(|p| vec![p.to_string()])
            .unwrap_or_default();
    }
    if kind == "data" {
        dialog = dialog.add_filter(
            "Excel, CSV, Parquet",
            &["xlsx", "csv", "tsv", "txt", "parquet"],
        );
    }
    let picked = if multiple {
        dialog.blocking_pick_files().unwrap_or_default()
    } else {
        dialog.blocking_pick_file().into_iter().collect()
    };
    picked.into_iter().map(|p| p.to_string()).collect()
}

#[tauri::command]
async fn pick_save(app: AppHandle, name: String, extension: String) -> Option<String> {
    app.dialog()
        .file()
        .set_file_name(name)
        .add_filter(extension.to_uppercase(), &[extension.as_str()])
        .blocking_save_file()
        .map(|p| p.to_string())
}

/// Показать папку проекта в проводнике. Открывается только папка, где лежит проект: ничего не запускается и не создаётся.
#[tauri::command]
fn reveal_path(path: String) -> Result<(), String> {
    let dir = std::path::Path::new(&path);
    if !is_project_dir(dir) {
        return Err("это не папка проекта".into());
    }
    let windows = std::env::var_os("SystemRoot").ok_or("нет SystemRoot")?;
    std::process::Command::new(std::path::Path::new(&windows).join("explorer.exe"))
        .arg(dir)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// Последнее показанное уведомление.
#[derive(Default)]
struct Shown(Mutex<Option<windows::UI::Notifications::ToastNotification>>);

/// Уведомление Windows. Показывается, только если окно не на виду: сидящему перед ответом человеку оно не нужно.
/// Имя отправителя — то же, что у ярлыка установщика; без ярлыка (разработка) Windows откажет, и остаётся мигание на панели задач.
#[tauri::command]
async fn notify(app: AppHandle, title: String, body: String) -> Result<(), String> {
    let Some(window) = app.get_webview_window("main") else { return Ok(()) };
    if window.is_focused().unwrap_or(false) {
        return Ok(());
    }
    let _ = window.request_user_attention(Some(tauri::UserAttentionType::Informational));
    toast(&app, &title, &body).map_err(|e| e.message().to_string())
}

fn toast(app: &AppHandle, title: &str, body: &str) -> windows::core::Result<()> {
    use windows::core::{IInspectable, HSTRING};
    use windows::Foundation::TypedEventHandler;
    use windows::UI::Notifications::{ToastNotification, ToastNotificationManager, ToastTemplateType};
    let xml = ToastNotificationManager::GetTemplateContent(ToastTemplateType::ToastText02)?;
    let lines = xml.GetElementsByTagName(&HSTRING::from("text"))?;
    for (i, text) in [title, body].into_iter().enumerate() {
        // текст кладётся узлом, а не строкой разметки: угловые скобки в нём ничего не меняют
        lines.Item(i as u32)?.AppendChild(&xml.CreateTextNode(&HSTRING::from(text))?)?;
    }
    let toast = ToastNotification::CreateToastNotification(&xml)?;
    let handle = app.clone();
    toast.Activated(&TypedEventHandler::<ToastNotification, IInspectable>::new(move |_, _| {
        if let Some(window) = handle.get_webview_window("main") {
            let _ = window.unminimize();
            let _ = window.set_focus();
        }
        Ok(())
    }))?;
    ToastNotificationManager::CreateToastNotifierWithId(&HSTRING::from(app.config().identifier.as_str()))?.Show(&toast)?;
    *app.state::<Shown>().0.lock().unwrap() = Some(toast); // пока хранится, щелчок по нему открывает окно
    Ok(())
}

fn is_project_dir(dir: &std::path::Path) -> bool {
    dir.is_absolute() && dir.join("project.yaml").is_file()
}

#[cfg(test)]
mod tests {
    use super::{fit, is_project_dir};

    #[test]
    fn window_never_exceeds_the_free_part_of_the_screen() {
        let (want, min) = ((1440.0, 900.0), (1024.0, 680.0));
        assert_eq!(fit(want, min, (1920.0, 1032.0)), (want, min));
        assert_eq!(fit(want, min, (1536.0, 816.0)), ((1440.0, 816.0), min)); // 1920×1080 при 125 %
        assert_eq!(fit(want, min, (1093.0, 566.0)), ((1093.0, 566.0), (1024.0, 566.0))); // 1366×768 при 125 %
    }

    #[test]
    fn only_a_project_folder_can_be_shown() {
        let base = std::env::temp_dir().join(format!("provenum-reveal-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        assert!(!is_project_dir(&base));
        std::fs::write(base.join("project.yaml"), "name: x").unwrap();
        assert!(is_project_dir(&base));
        assert!(!is_project_dir(&base.join("project.yaml")));
        assert!(!is_project_dir(std::path::Path::new("relative")));
        std::fs::remove_dir_all(&base).unwrap();
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            let closing = app.state::<Closing>();
            if closing.started.load(Ordering::SeqCst) {
                closing.again.store(true, Ordering::SeqCst);
                return;
            }
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(core::Core::default())
        .manage(Closing::default())
        .manage(Shown::default())
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                ask_close(window.app_handle());
            }
        })
        .setup(|app| {
            let _ = fit_window(app); // не вышло узнать экран — остаётся обычный размер
            // Не запустилось — окно всё равно откроется и покажет, что случилось.
            let _ = app.state::<core::Core>().start(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            rpc,
            core_restart,
            close_answer,
            pick_files,
            pick_save,
            reveal_path,
            notify
        ])
        .run(tauri::generate_context!())
        .expect("окно не запустилось");
}

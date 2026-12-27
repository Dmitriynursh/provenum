//! Provenum-setup: окно установки. Внутри файла лежит установщик NSIS (см. payload.rs); окно проверяет его и запускает с /S.
//! Ключи: `/VERIFY` только проверить файл (0 цел, 10 повреждён), `/S` без окна, `/D=папка` (последним, без кавычек), `/NS` без ярлыков (передаётся в NSIS как есть).
#![windows_subsystem = "windows"]

mod engine;
mod i18n;
mod payload;
mod plan;
mod sys;
mod text;
mod ui;

use payload::{Meta, Payload};
use std::path::PathBuf;

struct Args {
    silent: bool,
    verify: bool,
    dir: Option<PathBuf>,
    passthrough: Vec<String>,
    demo: Option<String>,
}

fn command_line() -> String {
    unsafe {
        let p = windows_sys::Win32::System::Environment::GetCommandLineW();
        let mut n = 0;
        while *p.add(n) != 0 {
            n += 1;
        }
        String::from_utf16_lossy(std::slice::from_raw_parts(p, n))
    }
}

/// Разбор по правилам NSIS: всё после `/D=` до конца строки это папка, пробелы и кириллица допустимы.
fn parse_args(cmd: &str) -> Args {
    let mut a = Args { silent: false, verify: false, dir: None, passthrough: vec![], demo: None };
    let (head, dir) = match cmd.to_ascii_uppercase().find("/D=") {
        Some(i) => (&cmd[..i], Some(cmd[i + 3..].trim().trim_matches('"').to_string())),
        None => (cmd, None),
    };
    a.dir = dir.filter(|d| !d.is_empty()).map(PathBuf::from);
    // первое слово — сам exe (возможно, в кавычках)
    let rest = match head.trim_start().strip_prefix('"') {
        Some(r) => r.split_once('"').map_or("", |x| x.1),
        None => head.trim_start().split_once(char::is_whitespace).map_or("", |x| x.1),
    };
    for w in rest.split_whitespace() {
        let u = w.to_ascii_uppercase();
        if u == "/S" {
            a.silent = true;
        } else if u == "/VERIFY" {
            a.verify = true;
        } else if u == "/NS" {
            a.passthrough.push("/NS".into());
        } else if let Some(d) = u.strip_prefix("/DEMO=") {
            a.demo = Some(w[w.len() - d.len()..].to_string());
        }
    }
    a
}

fn fallback_payload() -> Payload {
    let product = std::env::var("PROVENUM_INSTALLER_PRODUCT").unwrap_or_else(|_| "Provenum".into());
    Payload {
        nsis_off: 0,
        nsis_len: 0,
        hash: [0; 32],
        meta: Meta {
            uninst_key: format!("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{product}"),
            product,
            version: env!("CARGO_PKG_VERSION").into(),
            exe: "provenum.exe".into(),
            installed_bytes: 192 << 20,
        },
    }
}

fn main() {
    std::process::exit(real_main());
}

fn real_main() -> i32 {
    let args = parse_args(&command_line());
    let src = sys::exe_path();
    let (payload, damaged) = match payload::read_file(&src) {
        Ok(p) => (p, false),
        Err(_) => (fallback_payload(), true),
    };
    if args.verify {
        // проверка целостности без установки: 0 цел, 10 повреждён
        return match (damaged, payload::verify(&src, &payload)) {
            (false, Ok(())) => plan::code::OK,
            _ => plan::code::CORRUPT,
        };
    }
    let meta = payload.meta.clone();
    let prev = sys::previous_install(&meta.uninst_key, &meta.exe);
    let default_dir = PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_else(|_| "C:\\Users\\Public".into())).join(&meta.product);
    let (dir, update_from) = match (&args.dir, &prev) {
        (Some(d), Some((pd, v))) if d.to_string_lossy().trim_end_matches('\\').eq_ignore_ascii_case(pd.to_string_lossy().trim_end_matches('\\')) => (d.clone(), Some(v.clone())),
        (Some(d), _) => (d.clone(), None),
        (None, Some((pd, v))) => (pd.clone(), Some(v.clone())),
        (None, None) => (default_dir, None),
    };
    let ru = sys::is_russian();

    if args.silent {
        if damaged {
            sys::console_print(&i18n::fail_text(ru, &engine::Fail::Corrupt).1);
            return plan::code::CORRUPT;
        }
        let cfg = engine::Config { payload, src, dir, desktop_shortcut: true, passthrough: args.passthrough, wait_for_close: false };
        let ctx = engine::Ctx::new(std::sync::Arc::new(|| {}));
        return match engine::run(&cfg, &ctx) {
            Ok(()) => plan::code::OK,
            Err(f) => {
                let (title, body) = i18n::fail_text(ru, &f);
                let extra = if let engine::Fail::Nsis(c) = &f { format!(" (NSIS {c})") } else { String::new() };
                sys::console_print(&format!("{title}{extra}: {body}"));
                f.exit_code()
            }
        };
    }

    let desktop_default = match (&update_from, engine::desktop_link(&meta.product)) {
        (Some(_), Some(l)) => l.exists(),
        _ => true,
    };
    ui::run(ui::Params { payload, src, dir, update_from, desktop_default, demo: args.demo })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn args_follow_nsis_rules() {
        let a = parse_args(r#""C:\Users\Я\Downloads\Provenum-0.1.0-setup.exe" /S /NS /D=D:\Моя папка\Provenum"#);
        assert!(a.silent);
        assert_eq!(a.passthrough, vec!["/NS"]);
        assert_eq!(a.dir, Some(PathBuf::from(r"D:\Моя папка\Provenum")));
        let a = parse_args(r"setup.exe /d=C:\x y");
        assert!(!a.silent);
        assert_eq!(a.dir, Some(PathBuf::from(r"C:\x y")));
        let a = parse_args(r"C:\a b\setup.exe");
        assert!(!a.silent && a.dir.is_none());
        let a = parse_args(r"setup.exe /DEMO=install:62");
        assert_eq!(a.demo.as_deref(), Some("install:62"));
    }
}

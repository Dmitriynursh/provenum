//! Ход установки: проверки, распаковка файла установки, запуск NSIS и наблюдение за ним. Работает в своём потоке.
//! Программу, которая уже запущена, сам установщик никогда не завершает.

use crate::payload::{self, Payload, PayloadError};
use crate::plan::{self, code, FolderProblem};
use crate::sys;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

#[derive(Clone, Debug, PartialEq)]
pub enum Fail {
    Corrupt,
    Running(Vec<String>),
    NoSpace { need: u64, have: u64 },
    NoAccess,
    BadFolder(FolderProblem),
    Downgrade(String),
    Nsis(u32),
    /// NSIS сказал «готово», но программы в папке нет.
    Incomplete,
    Io(String),
    Cancelled,
}

impl Fail {
    pub fn exit_code(&self) -> i32 {
        match self {
            Fail::Corrupt => code::CORRUPT,
            Fail::Running(_) => code::RUNNING,
            Fail::NoSpace { .. } => code::NO_SPACE,
            Fail::NoAccess => code::NO_ACCESS,
            Fail::BadFolder(_) => code::BAD_FOLDER,
            Fail::Downgrade(_) => code::DOWNGRADE,
            Fail::Nsis(_) => code::NSIS,
            Fail::Incomplete | Fail::Io(_) => code::FAILED,
            Fail::Cancelled => code::CANCELLED,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Idle,
    Checking,
    WaitClose,
    Unpacking,
    /// NSIS запущен: прервать нельзя.
    Installing,
    Done,
    Failed,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stage {
    Check,
    Unpack,
    Prepare,
    App,
    Core,
    Finish,
}

#[derive(Clone, Debug)]
pub struct Status {
    pub phase: Phase,
    pub stage: Stage,
    /// Настоящий ход 0..=1; 1 только при успешном выходе NSIS.
    pub progress: f32,
    pub fail: Option<Fail>,
    pub busy_names: Vec<String>,
}

impl Status {
    pub fn new() -> Status {
        Status { phase: Phase::Idle, stage: Stage::Check, progress: 0.0, fail: None, busy_names: vec![] }
    }
}

pub struct Config {
    pub payload: Payload,
    pub src: PathBuf,
    pub dir: PathBuf,
    pub desktop_shortcut: bool,
    /// Ключи для NSIS как есть (в тихом режиме `/NS`).
    pub passthrough: Vec<String>,
    /// Ждать закрытия программы (с окном) или сразу отказаться (тихий режим).
    pub wait_for_close: bool,
}

#[derive(Clone)]
pub struct Ctx {
    pub status: Arc<Mutex<Status>>,
    pub cancel: Arc<AtomicBool>,
    pub notify: Arc<dyn Fn() + Send + Sync>,
}

impl Ctx {
    pub fn new(notify: Arc<dyn Fn() + Send + Sync>) -> Ctx {
        Ctx { status: Arc::new(Mutex::new(Status::new())), cancel: Arc::new(AtomicBool::new(false)), notify }
    }
    fn set(&self, f: impl FnOnce(&mut Status)) {
        f(&mut self.status.lock().unwrap());
        (self.notify)();
    }
    pub fn snapshot(&self) -> Status {
        self.status.lock().unwrap().clone()
    }
    fn cancelled(&self) -> bool {
        self.cancel.load(Ordering::SeqCst)
    }
}

pub fn desktop_link(product: &str) -> Option<PathBuf> {
    sys::desktop_dir().map(|d| d.join(format!("{product}.lnk")))
}

/// Запуск и ожидание. Результат кладётся в `ctx.status`.
pub fn run(cfg: &Config, ctx: &Ctx) -> Result<(), Fail> {
    let mut created: Vec<PathBuf> = Vec::new();
    let mut tmp: Option<PathBuf> = None;
    let mut started = false;
    let r = steps(cfg, ctx, &mut created, &mut tmp, &mut started);
    if let Some(t) = &tmp {
        for _ in 0..20 {
            if std::fs::remove_dir_all(t).is_ok() || !t.exists() {
                break;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
    }
    match &r {
        Ok(()) => ctx.set(|s| {
            s.phase = Phase::Done;
            s.progress = 1.0;
        }),
        Err(f) => {
            if !started {
                plan::remove_created(&created);
            }
            let f = f.clone();
            ctx.set(|s| {
                s.phase = Phase::Failed;
                s.fail = Some(f);
            });
        }
    }
    r
}

fn steps(cfg: &Config, ctx: &Ctx, created: &mut Vec<PathBuf>, tmp: &mut Option<PathBuf>, started: &mut bool) -> Result<(), Fail> {
    let meta = &cfg.payload.meta;
    ctx.set(|s| {
        s.phase = Phase::Checking;
        s.stage = Stage::Check;
    });
    let dir = plan::check_path_text(&cfg.dir.to_string_lossy()).map_err(Fail::BadFolder)?;

    // 1. программа не должна быть запущена: закрывать её должен человек
    let mut announced = false;
    loop {
        let busy = sys::running_in(&dir);
        if busy.is_empty() {
            break;
        }
        let names: Vec<String> = busy.into_iter().map(|(_, n)| n).collect();
        if !cfg.wait_for_close {
            return Err(Fail::Running(names));
        }
        if !announced || ctx.snapshot().busy_names != names {
            announced = true;
            ctx.set(|s| {
                s.phase = Phase::WaitClose;
                s.busy_names = names.clone();
            });
        }
        if ctx.cancelled() {
            return Err(Fail::Cancelled);
        }
        std::thread::sleep(Duration::from_millis(400));
    }
    if announced {
        ctx.set(|s| {
            s.phase = Phase::Checking;
            s.busy_names.clear();
        });
    }
    if ctx.cancelled() {
        return Err(Fail::Cancelled);
    }

    // 2. более новую версию старой не заменяем
    let prev = sys::previous_install(&meta.uninst_key, &meta.exe);
    if let Some((_, ver)) = &prev {
        if !ver.is_empty() && plan::compare_versions(ver, &meta.version) == std::cmp::Ordering::Greater {
            return Err(Fail::Downgrade(ver.clone()));
        }
    }

    // 3. папка: создаётся и проверяется записью
    *created = plan::probe_folder(&dir).map_err(|p| match p {
        FolderProblem::NoAccess => Fail::NoAccess,
        o => Fail::BadFolder(o),
    })?;

    // 4. место на диске установки и на диске временных файлов
    let tmp_base = std::env::temp_dir();
    let same = sys::volume_of(&dir) == sys::volume_of(&tmp_base);
    let (need_t, need_tmp) = plan::space_needed(meta.installed_bytes, cfg.payload.nsis_len, same);
    // уже стоящие файлы заменяются, поэтому при обновлении нужное место меньше на их размер
    let existing = if prev.is_some() { sys::dir_size(&dir) } else { 0 };
    let need_t = need_t.saturating_sub(existing.min(meta.installed_bytes));
    for (path, need) in [(&dir, need_t), (&tmp_base, need_tmp)] {
        if need > 0 {
            if let Some(have) = sys::free_space(path) {
                if have < need {
                    return Err(Fail::NoSpace { need, have });
                }
            }
        }
    }
    if ctx.cancelled() {
        return Err(Fail::Cancelled);
    }

    // 5. распаковка во временную папку со случайным именем с проверкой хеша
    let t = sys::make_temp_dir().map_err(|_| Fail::NoAccess)?;
    *tmp = Some(t.clone());
    let setup = t.join("setup.exe");
    ctx.set(|s| {
        s.phase = Phase::Unpacking;
        s.stage = Stage::Unpack;
    });
    let mut last = Instant::now() - Duration::from_secs(1);
    let ok = payload::extract(&cfg.src, &cfg.payload, &setup, |done, total| {
        if last.elapsed() > Duration::from_millis(60) || done == total {
            last = Instant::now();
            let p = plan::overall(plan::ratio(done, total), 0.0, false);
            ctx.set(|s| s.progress = p);
        }
        !ctx.cancelled()
    })
    .map_err(|e| match e {
        PayloadError::HashMismatch | PayloadError::Damaged | PayloadError::NoPayload => Fail::Corrupt,
        PayloadError::Io(m) => Fail::Io(m),
    })?;
    if !ok {
        return Err(Fail::Cancelled);
    }
    if ctx.cancelled() {
        return Err(Fail::Cancelled);
    }

    // 6. NSIS: дальше прервать нельзя
    let link = desktop_link(&meta.product);
    let link_existed = link.as_ref().map_or(true, |l| l.exists());
    let mut cmd = format!("\"{}\" /S", setup.display());
    for a in &cfg.passthrough {
        cmd.push(' ');
        cmd.push_str(a);
    }
    cmd.push_str(&format!(" /D={}", dir.display())); // последним и без кавычек: так требует NSIS
    // последняя проверка перед запуском: окно гонки с открытием программы минимально
    let busy = sys::running_in(&dir);
    if !busy.is_empty() {
        return Err(Fail::Running(busy.into_iter().map(|(_, n)| n).collect()));
    }
    let base = sys::dir_size(&dir);
    let child = sys::spawn_raw(&cmd, Some(&t)).map_err(|e| Fail::Io(e.to_string()))?;
    *started = true;
    ctx.set(|s| {
        s.phase = Phase::Installing;
        s.stage = Stage::Prepare;
    });
    let code = monitor(cfg, ctx, &child, &dir, base);
    if code != 0 {
        return Err(Fail::Nsis(code));
    }
    // NSIS мог сказать «готово», ничего не сделав: проверяем результат
    if !dir.join(&meta.exe).is_file() || sys::reg_read_string(&meta.uninst_key, "UninstallString").is_none() {
        return Err(Fail::Incomplete);
    }
    // ярлык на рабочем столе: NSIS создаёт его всегда, лишний убираем, если его не было до нас
    if !cfg.desktop_shortcut && !link_existed && !cfg.passthrough.iter().any(|a| a.eq_ignore_ascii_case("/NS")) {
        if let Some(l) = &link {
            let _ = std::fs::remove_file(l);
        }
    }
    Ok(())
}

fn monitor(cfg: &Config, ctx: &Ctx, child: &sys::Child, dir: &Path, base: u64) -> u32 {
    let meta = &cfg.payload.meta;
    let mut last_walk = Instant::now() - Duration::from_secs(10);
    let mut dir_ratio = 0.0f32;
    let mut touched_ratio = 0.0f32;
    let started = std::time::SystemTime::now() - Duration::from_secs(2);
    let mut progress = plan::overall(1.0, 0.0, false);
    let trace = std::env::var_os("PROVENUM_INSTALLER_TRACE").map(PathBuf::from);
    let t0 = Instant::now();
    loop {
        if let Some(c) = child.wait(120) {
            return c;
        }
        if last_walk.elapsed() > Duration::from_millis(450) {
            last_walk = Instant::now();
            let now = sys::dir_size(dir);
            dir_ratio = dir_ratio.max(plan::ratio(now.saturating_sub(base), meta.installed_bytes));
            touched_ratio = touched_ratio.max(plan::ratio(sys::touched_bytes(dir, started), meta.installed_bytes));
        }
        if let Some(tp) = &trace {
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(tp) {
                let _ = writeln!(f, "{:.2} read={} dir_ratio={:.4}", t0.elapsed().as_secs_f32(), child.read_bytes(), dir_ratio);
            }
        }
        let read = child.read_bytes();
        let inst = plan::install_ratio(if read > 0 { Some(read) } else { None }, cfg.payload.nsis_len, dir_ratio, touched_ratio);
        let p = plan::overall(1.0, inst, false).max(progress);
        progress = p;
        let stage = if inst >= 0.985 {
            Stage::Finish
        } else if dir.join("core").exists() {
            Stage::Core
        } else if inst > 0.0 {
            Stage::App
        } else {
            Stage::Prepare
        };
        if ctx.snapshot().progress != progress || ctx.snapshot().stage != stage {
            ctx.set(|s| {
                s.progress = progress;
                s.stage = stage;
            });
        }
    }
}

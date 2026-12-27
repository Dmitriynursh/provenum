//! Ядро — отдельный процесс. Здесь только пересылка строк: ни разбора смысла, ни решений.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager};
use tokio::sync::oneshot;

const MAX_MESSAGE: u64 = 8 * 1024 * 1024;

type Reply = Result<Value, Value>;
type Pending = Arc<Mutex<HashMap<u64, oneshot::Sender<Reply>>>>;

struct Running {
    child: Child,
    stdin: ChildStdin,
    pending: Pending,
    /// Остановлено нами: сообщать окну «ядро остановилось» не нужно.
    planned: Arc<AtomicBool>,
    _job: job::Job,
}

#[derive(Default)]
pub struct Core {
    running: Mutex<Option<Running>>,
    next: AtomicU64,
}

fn failure(code: &str, message: &str) -> Value {
    json!({ "code": code, "message": message })
}

fn command(app: &AppHandle) -> Result<Command, String> {
    let mut cmd;
    if cfg!(debug_assertions) {
        // Разработка: ядро из репозитория.
        let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        cmd = Command::new(repo.join(".venv/Scripts/python.exe"));
        cmd.current_dir(repo);
    } else {
        let core = app
            .path()
            .resource_dir()
            .map_err(|e| e.to_string())?
            .join("core");
        cmd = Command::new(core.join("python/python.exe"));
        cmd.current_dir(core);
    }
    cmd.args(["-X", "utf8", "-m", "analyst.service"]);
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // без чёрного окна
    }
    Ok(cmd)
}

impl Core {
    pub fn start(&self, app: &AppHandle) -> Result<(), String> {
        let mut slot = self.running.lock().unwrap();
        if let Some(old) = slot.as_mut() {
            if matches!(old.child.try_wait(), Ok(None)) {
                return Ok(());
            }
        }
        let mut child = command(app)?.spawn().map_err(|e| e.to_string())?;
        let job = job::Job::hold(&child)?;
        let stdin = child.stdin.take().ok_or("нет ввода ядра")?;
        let stdout = child.stdout.take().ok_or("нет вывода ядра")?;
        let pending: Pending = Arc::default();
        let planned: Arc<AtomicBool> = Arc::default();
        let (table, handle, quiet) = (pending.clone(), app.clone(), planned.clone());
        std::thread::spawn(move || {
            read(stdout, &table, &handle);
            // Ядро остановилось: никто не должен ждать вечно.
            for (_, tx) in table.lock().unwrap().drain() {
                let _ = tx.send(Err(failure("core_stopped", "Ядро программы остановилось")));
            }
            if !quiet.load(Ordering::SeqCst) {
                let _ = handle.emit(
                    "core-event",
                    json!({ "type": "core.stopped", "reason": "exit" }),
                );
            }
        });
        *slot = Some(Running {
            child,
            stdin,
            pending,
            planned,
            _job: job,
        });
        Ok(())
    }

    /// Закрыть ввод и дать ядру прибрать за собой: остановить расчёты, снять профили изоляции.
    /// Не уложилось в срок — задание Windows снимет его вместе с помощниками.
    pub fn stop(&self, wait: Duration) {
        let Some(run) = self.running.lock().unwrap().take() else {
            return;
        };
        let Running {
            mut child,
            stdin,
            planned,
            _job,
            ..
        } = run;
        planned.store(true, Ordering::SeqCst);
        drop(stdin);
        let end = Instant::now() + wait;
        while Instant::now() < end {
            if !matches!(child.try_wait(), Ok(None)) {
                break;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    pub fn restart(&self, app: &AppHandle) -> Result<(), String> {
        self.stop(Duration::from_secs(3));
        self.start(app)
    }

    pub async fn call(&self, method: String, params: Value) -> Reply {
        let id = self.next.fetch_add(1, Ordering::Relaxed) + 1;
        let mut line =
            json!({ "jsonrpc": "2.0", "id": id, "method": method, "params": params }).to_string();
        if line.len() as u64 > MAX_MESSAGE {
            return Err(failure("too_large", "Слишком большое сообщение"));
        }
        line.push('\n');
        let (tx, rx) = oneshot::channel();
        {
            let mut slot = self.running.lock().unwrap();
            let run = slot
                .as_mut()
                .ok_or_else(|| failure("core_stopped", "Ядро программы не запущено"))?;
            run.pending.lock().unwrap().insert(id, tx);
            if run
                .stdin
                .write_all(line.as_bytes())
                .and_then(|_| run.stdin.flush())
                .is_err()
            {
                run.pending.lock().unwrap().remove(&id);
                return Err(failure("core_stopped", "Ядро программы остановилось"));
            }
        }
        rx.await
            .unwrap_or_else(|_| Err(failure("core_stopped", "Ядро программы остановилось")))
    }
}

fn read(stdout: impl Read, pending: &Pending, app: &AppHandle) {
    let mut reader = BufReader::new(stdout);
    let mut line = Vec::new();
    loop {
        line.clear();
        match reader
            .by_ref()
            .take(MAX_MESSAGE + 1)
            .read_until(b'\n', &mut line)
        {
            Ok(0) | Err(_) => return,
            Ok(_) if line.last() != Some(&b'\n') => return, // обрыв или превышение предела
            Ok(_) => {}
        }
        let Ok(mut message) = serde_json::from_slice::<Value>(&line) else {
            continue;
        };
        if let Some(id) = message.get("id").and_then(Value::as_u64) {
            let reply = match message.get_mut("error") {
                Some(e) => Err(match e.get_mut("data") {
                    Some(d) if d.is_object() => d.take(),
                    _ => failure(
                        "internal",
                        e.get("message")
                            .and_then(Value::as_str)
                            .unwrap_or("Ошибка ядра"),
                    ),
                }),
                None => Ok(message
                    .get_mut("result")
                    .map(Value::take)
                    .unwrap_or(Value::Null)),
            };
            if let Some(tx) = pending.lock().unwrap().remove(&id) {
                let _ = tx.send(reply);
            }
        } else if message.get("method").and_then(Value::as_str) == Some("event") {
            if let Some(params) = message.get_mut("params") {
                let _ = app.emit("core-event", params.take());
            }
        }
    }
}

/// Ядро и его помощники живут не дольше окна, даже если окно снято принудительно.
mod job {
    use std::process::Child;

    #[cfg(windows)]
    pub struct Job(isize);

    #[cfg(windows)]
    impl Job {
        pub fn hold(child: &Child) -> Result<Self, String> {
            use std::os::windows::io::AsRawHandle;
            use windows_sys::Win32::System::JobObjects::*;
            unsafe {
                let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if job.is_null() {
                    return Err("не создано задание Windows".into());
                }
                let held = Job(job as isize);
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let size = std::mem::size_of_val(&info) as u32;
                if SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as _,
                    size,
                ) == 0
                    || AssignProcessToJobObject(job, child.as_raw_handle() as _) == 0
                {
                    return Err("ядро не привязано к окну".into());
                }
                Ok(held)
            }
        }
    }

    #[cfg(windows)]
    impl Drop for Job {
        fn drop(&mut self) {
            unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0 as _) };
        }
    }

    #[cfg(not(windows))]
    pub struct Job;

    #[cfg(not(windows))]
    impl Job {
        pub fn hold(_: &Child) -> Result<Self, String> {
            Ok(Job)
        }
    }
}

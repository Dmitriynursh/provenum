//! Вызовы Windows: процессы, реестр, диск, системное окно папок, значок хода в панели задач.

use std::ffi::c_void;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};
use windows_sys::core::GUID;
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Storage::FileSystem::*;
use windows_sys::Win32::System::Com::*;
use windows_sys::Win32::System::Diagnostics::ToolHelp::*;
use windows_sys::Win32::System::Registry::*;
use windows_sys::Win32::System::Threading::*;
use windows_sys::Win32::UI::Shell::*;

pub fn wide(s: impl AsRef<std::ffi::OsStr>) -> Vec<u16> {
    s.as_ref().encode_wide().chain(std::iter::once(0)).collect()
}

pub fn from_wide(buf: &[u16]) -> String {
    let n = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
    std::ffi::OsString::from_wide(&buf[..n]).to_string_lossy().into_owned()
}

pub fn exe_path() -> PathBuf {
    std::env::current_exe().unwrap_or_default()
}

/// Каталог для временных файлов с неугадываемым именем; создаётся только если такого ещё нет.
pub fn make_temp_dir() -> std::io::Result<PathBuf> {
    use std::hash::{BuildHasher, Hasher};
    let base = std::env::temp_dir();
    for _ in 0..20 {
        let mut name = String::from("provenum-setup-");
        for _ in 0..2 {
            let mut h = std::collections::hash_map::RandomState::new().build_hasher();
            h.write_u32(std::process::id());
            h.write_u128(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_nanos()));
            name.push_str(&format!("{:016x}", h.finish()));
        }
        let p = base.join(name);
        match std::fs::create_dir(&p) {
            Ok(()) => return Ok(p),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    }
    Err(std::io::Error::new(std::io::ErrorKind::AlreadyExists, "temp"))
}

/// Свободное место на диске, где лежит (или будет лежать) путь.
pub fn free_space(path: &Path) -> Option<u64> {
    let mut p = path.to_path_buf();
    while !p.exists() {
        p = p.parent()?.to_path_buf();
    }
    let w = wide(&p);
    let mut free = 0u64;
    unsafe { (GetDiskFreeSpaceExW(w.as_ptr(), &mut free, null_mut(), null_mut()) != 0).then_some(free) }
}

pub fn volume_of(path: &Path) -> String {
    let mut p = path.to_path_buf();
    while !p.exists() {
        match p.parent() {
            Some(x) => p = x.to_path_buf(),
            None => break,
        }
    }
    let w = wide(&p);
    let mut buf = [0u16; 260];
    unsafe {
        if GetVolumePathNameW(w.as_ptr(), buf.as_mut_ptr(), buf.len() as u32) != 0 {
            return from_wide(&buf).to_lowercase();
        }
    }
    String::new()
}

fn norm(p: &str) -> String {
    p.replace('/', "\\").trim_end_matches('\\').to_lowercase()
}

/// Процессы, чей exe лежит внутри `dir` (сама программа и ядро). Свой процесс не считается.
pub fn running_in(dir: &Path) -> Vec<(u32, String)> {
    let root = format!("{}\\", norm(&dir.to_string_lossy()));
    let me = std::process::id();
    let mut out = Vec::new();
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap == INVALID_HANDLE_VALUE {
            return out;
        }
        let mut e: PROCESSENTRY32W = std::mem::zeroed();
        e.dwSize = std::mem::size_of::<PROCESSENTRY32W>() as u32;
        let mut ok = Process32FirstW(snap, &mut e);
        while ok != 0 {
            if e.th32ProcessID != me && e.th32ProcessID != 0 {
                let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, e.th32ProcessID);
                if !h.is_null() {
                    let mut buf = [0u16; 1024];
                    let mut n = buf.len() as u32;
                    if QueryFullProcessImageNameW(h, 0, buf.as_mut_ptr(), &mut n) != 0 {
                        let path = from_wide(&buf[..n as usize]);
                        if norm(&path).starts_with(&root) {
                            out.push((e.th32ProcessID, from_wide(&e.szExeFile)));
                        }
                    }
                    CloseHandle(h);
                }
            }
            ok = Process32NextW(snap, &mut e);
        }
        CloseHandle(snap);
    }
    out
}

pub fn reg_read_string(key: &str, value: &str) -> Option<String> {
    unsafe {
        let mut h: HKEY = null_mut();
        let k = wide(key);
        if RegOpenKeyExW(HKEY_CURRENT_USER, k.as_ptr(), 0, KEY_READ, &mut h) != 0 {
            return None;
        }
        let v = wide(value);
        let mut size = 0u32;
        let mut ty = 0u32;
        let mut r = RegQueryValueExW(h, v.as_ptr(), null(), &mut ty, null_mut(), &mut size);
        let mut res = None;
        if r == 0 && (ty == REG_SZ || ty == REG_EXPAND_SZ) && size >= 2 {
            let mut buf = vec![0u16; size as usize / 2 + 1];
            r = RegQueryValueExW(h, v.as_ptr(), null(), &mut ty, buf.as_mut_ptr() as *mut u8, &mut size);
            if r == 0 {
                res = Some(from_wide(&buf));
            }
        }
        RegCloseKey(h);
        res
    }
}

/// Прежняя установка: (папка, версия) из записи в списке программ.
pub fn previous_install(uninst_key: &str, exe: &str) -> Option<(PathBuf, String)> {
    let s = reg_read_string(uninst_key, "UninstallString")?;
    let s = s.trim().trim_matches('"').to_string();
    let dir = Path::new(&s).parent()?.to_path_buf();
    if !dir.join(exe).is_file() {
        return None;
    }
    let ver = reg_read_string(uninst_key, "DisplayVersion").unwrap_or_default();
    Some((dir, ver))
}

/// Размер каталога по файлам.
pub fn dir_size(dir: &Path) -> u64 {
    fn walk(d: &Path, acc: &mut u64) {
        let Ok(rd) = std::fs::read_dir(d) else { return };
        for e in rd.flatten() {
            let Ok(ft) = e.file_type() else { continue };
            if ft.is_dir() {
                walk(&e.path(), acc);
            } else if let Ok(m) = e.metadata() {
                *acc += m.len();
            }
        }
    }
    let mut n = 0;
    walk(dir, &mut n);
    n
}

/// Размер файлов, созданных или изменённых не раньше `since` (для обновления на месте).
pub fn touched_bytes(dir: &Path, since: std::time::SystemTime) -> u64 {
    fn walk(d: &Path, since: std::time::SystemTime, acc: &mut u64) {
        let Ok(rd) = std::fs::read_dir(d) else { return };
        for e in rd.flatten() {
            let Ok(ft) = e.file_type() else { continue };
            if ft.is_dir() {
                walk(&e.path(), since, acc);
            } else if let Ok(m) = e.metadata() {
                let t = m.modified().ok().into_iter().chain(m.created().ok()).max();
                if t.map_or(false, |t| t >= since) {
                    *acc += m.len();
                }
            }
        }
    }
    let mut n = 0;
    walk(dir, since, &mut n);
    n
}

pub struct Child {
    pub handle: HANDLE,
}

impl Drop for Child {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.handle) };
    }
}

/// Запустить программу с готовой командной строкой (нужно для `/D=` без кавычек, как требует NSIS).
pub fn spawn_raw(cmdline: &str, cwd: Option<&Path>) -> std::io::Result<Child> {
    unsafe {
        let mut si: STARTUPINFOW = std::mem::zeroed();
        si.cb = std::mem::size_of::<STARTUPINFOW>() as u32;
        let mut pi: PROCESS_INFORMATION = std::mem::zeroed();
        let mut cl = wide(cmdline);
        let cwdw = cwd.map(wide);
        let ok = CreateProcessW(null(), cl.as_mut_ptr(), null(), null(), 0, CREATE_NO_WINDOW, null(), cwdw.as_ref().map_or(null(), |c| c.as_ptr()), &si, &mut pi);
        if ok == 0 {
            return Err(std::io::Error::last_os_error());
        }
        CloseHandle(pi.hThread);
        Ok(Child { handle: pi.hProcess })
    }
}

impl Child {
    /// Ждать до `ms`; `Some(код)`, если процесс закончился.
    pub fn wait(&self, ms: u32) -> Option<u32> {
        unsafe {
            if WaitForSingleObject(self.handle, ms) == WAIT_OBJECT_0 {
                let mut c = 0u32;
                GetExitCodeProcess(self.handle, &mut c);
                Some(c)
            } else {
                None
            }
        }
    }

    /// Сколько байт процесс прочитал с диска за всё время.
    pub fn read_bytes(&self) -> u64 {
        unsafe {
            let mut io: IO_COUNTERS = std::mem::zeroed();
            if GetProcessIoCounters(self.handle, &mut io) != 0 { io.ReadTransferCount } else { 0 }
        }
    }
}

// ---------------------------------------------------------------- консоль для тихого режима

/// Тихий режим: сообщение в консоль родителя через WriteConsoleW (русский читается), а в перенаправленный вывод
/// (файл, канал) идёт UTF-8. Без консоли и без перенаправления молча.
pub fn console_print(msg: &str) {
    use windows_sys::Win32::System::Console::*;
    unsafe {
        AttachConsole(ATTACH_PARENT_PROCESS);
        let text = format!("{msg}\r\n");
        let out = GetStdHandle(STD_ERROR_HANDLE);
        let mut mode = 0u32;
        if !out.is_null() && out != INVALID_HANDLE_VALUE && GetConsoleMode(out, &mut mode) != 0 {
            let w: Vec<u16> = text.encode_utf16().collect();
            let mut n = 0u32;
            WriteConsoleW(out, w.as_ptr(), w.len() as u32, &mut n, null());
            return;
        }
        if !out.is_null() && out != INVALID_HANDLE_VALUE {
            // стандартный вывод ошибок перенаправлен: пишем в него UTF-8
            let mut n = 0u32;
            WriteFile(out, text.as_ptr(), text.len() as u32, &mut n, null_mut());
            return;
        }
        let name = wide("CONOUT$");
        let h = CreateFileW(name.as_ptr(), GENERIC_WRITE, FILE_SHARE_WRITE, null(), OPEN_EXISTING, 0, null_mut());
        if h != INVALID_HANDLE_VALUE {
            let w: Vec<u16> = text.encode_utf16().collect();
            let mut n = 0u32;
            WriteConsoleW(h, w.as_ptr(), w.len() as u32, &mut n, null());
            CloseHandle(h);
        }
    }
}

// ---------------------------------------------------------------- язык и движение

pub fn is_russian() -> bool {
    if let Ok(l) = std::env::var("PROVENUM_INSTALLER_LANG") {
        return l.to_lowercase().starts_with("ru");
    }
    unsafe { (windows_sys::Win32::Globalization::GetUserDefaultUILanguage() & 0x3ff) == 0x19 }
}

pub fn motion_allowed() -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::*;
    if std::env::var("PROVENUM_INSTALLER_NOMOTION").is_ok() {
        return false;
    }
    unsafe {
        let mut on: i32 = 1;
        SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &mut on as *mut i32 as *mut c_void, 0);
        on != 0
    }
}

// ---------------------------------------------------------------- рабочий стол

pub fn desktop_dir() -> Option<PathBuf> {
    unsafe {
        let mut p: *mut u16 = null_mut();
        if SHGetKnownFolderPath(&FOLDERID_Desktop, 0, null_mut(), &mut p) != 0 {
            return None;
        }
        let mut n = 0;
        while *p.add(n) != 0 {
            n += 1;
        }
        let s = std::ffi::OsString::from_wide(std::slice::from_raw_parts(p, n));
        CoTaskMemFree(p as *const c_void);
        Some(PathBuf::from(s))
    }
}

// ---------------------------------------------------------------- COM вручную

const CLSID_FILE_OPEN_DIALOG: GUID = GUID { data1: 0xDC1C5A9C, data2: 0xE88A, data3: 0x4DDE, data4: [0xA5, 0xA1, 0x60, 0xF8, 0x2A, 0x20, 0xAE, 0xF7] };
const IID_IFILE_OPEN_DIALOG: GUID = GUID { data1: 0xD57C7288, data2: 0xD4AD, data3: 0x4768, data4: [0xBE, 0x02, 0x9D, 0x96, 0x95, 0x32, 0xD9, 0x60] };
const IID_ISHELL_ITEM: GUID = GUID { data1: 0x43826D1E, data2: 0xE718, data3: 0x42EE, data4: [0xBC, 0x55, 0xA1, 0xE2, 0x61, 0xC3, 0x7B, 0xFE] };
const CLSID_TASKBAR_LIST: GUID = GUID { data1: 0x56FDF344, data2: 0xFD6D, data3: 0x11D0, data4: [0x95, 0x8A, 0x00, 0x60, 0x97, 0xC9, 0xE0, 0x90] };
const IID_ITASKBAR_LIST3: GUID = GUID { data1: 0xEA1AFB91, data2: 0x9E28, data3: 0x4B86, data4: [0x90, 0xE9, 0x9E, 0x9F, 0x8A, 0x5E, 0xEA, 0xFF] };

type Hr = i32;
unsafe fn vt(obj: *mut c_void, idx: usize) -> *const c_void {
    let table = *(obj as *const *const *const c_void);
    *table.add(idx)
}
unsafe fn release(obj: *mut c_void) {
    let f: unsafe extern "system" fn(*mut c_void) -> u32 = std::mem::transmute(vt(obj, 2));
    f(obj);
}

pub fn com_init() {
    unsafe { CoInitializeEx(null(), COINIT_APARTMENTTHREADED as u32) };
}

/// Системное окно выбора папки. `None`, если человек отказался.
pub fn pick_folder(owner: HWND, title: &str, initial: Option<&Path>) -> Option<PathBuf> {
    unsafe {
        let mut dlg: *mut c_void = null_mut();
        if CoCreateInstance(&CLSID_FILE_OPEN_DIALOG, null_mut(), CLSCTX_INPROC_SERVER, &IID_IFILE_OPEN_DIALOG, &mut dlg) < 0 || dlg.is_null() {
            return None;
        }
        let get_options: unsafe extern "system" fn(*mut c_void, *mut u32) -> Hr = std::mem::transmute(vt(dlg, 10));
        let set_options: unsafe extern "system" fn(*mut c_void, u32) -> Hr = std::mem::transmute(vt(dlg, 9));
        let set_title: unsafe extern "system" fn(*mut c_void, *const u16) -> Hr = std::mem::transmute(vt(dlg, 17));
        let set_folder: unsafe extern "system" fn(*mut c_void, *mut c_void) -> Hr = std::mem::transmute(vt(dlg, 12));
        let show: unsafe extern "system" fn(*mut c_void, HWND) -> Hr = std::mem::transmute(vt(dlg, 3));
        let get_result: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hr = std::mem::transmute(vt(dlg, 20));
        let mut opts = 0u32;
        get_options(dlg, &mut opts);
        set_options(dlg, opts | 0x20 | 0x40 | 0x800); // папки, только файловая система, путь должен существовать
        let t = wide(title);
        set_title(dlg, t.as_ptr());
        if let Some(init) = initial {
            let mut p = init.to_path_buf();
            while !p.is_dir() {
                match p.parent() {
                    Some(x) => p = x.to_path_buf(),
                    None => break,
                }
            }
            let w = wide(&p);
            let mut item: *mut c_void = null_mut();
            if SHCreateItemFromParsingName(w.as_ptr(), null_mut(), &IID_ISHELL_ITEM, &mut item) >= 0 && !item.is_null() {
                set_folder(dlg, item);
                release(item);
            }
        }
        let mut result = None;
        if show(dlg, owner) >= 0 {
            let mut item: *mut c_void = null_mut();
            if get_result(dlg, &mut item) >= 0 && !item.is_null() {
                let get_name: unsafe extern "system" fn(*mut c_void, i32, *mut *mut u16) -> Hr = std::mem::transmute(vt(item, 5));
                let mut name: *mut u16 = null_mut();
                if get_name(item, 0x80058000u32 as i32, &mut name) >= 0 && !name.is_null() {
                    let mut n = 0;
                    while *name.add(n) != 0 {
                        n += 1;
                    }
                    result = Some(PathBuf::from(std::ffi::OsString::from_wide(std::slice::from_raw_parts(name, n))));
                    CoTaskMemFree(name as *const c_void);
                }
                release(item);
            }
        }
        release(dlg);
        result
    }
}

/// Ход установки на кнопке в панели задач.
pub struct Taskbar(*mut c_void);

#[derive(Clone, Copy, PartialEq)]
pub enum TbState {
    None,
    Normal,
    Error,
    Paused,
}

impl Taskbar {
    pub fn new() -> Option<Taskbar> {
        unsafe {
            let mut o: *mut c_void = null_mut();
            if CoCreateInstance(&CLSID_TASKBAR_LIST, null_mut(), CLSCTX_INPROC_SERVER, &IID_ITASKBAR_LIST3, &mut o) < 0 || o.is_null() {
                return None;
            }
            let init: unsafe extern "system" fn(*mut c_void) -> Hr = std::mem::transmute(vt(o, 3));
            if init(o) < 0 {
                release(o);
                return None;
            }
            Some(Taskbar(o))
        }
    }

    pub fn set(&self, hwnd: HWND, state: TbState, ratio: f32) {
        unsafe {
            let set_value: unsafe extern "system" fn(*mut c_void, HWND, u64, u64) -> Hr = std::mem::transmute(vt(self.0, 9));
            let set_state: unsafe extern "system" fn(*mut c_void, HWND, i32) -> Hr = std::mem::transmute(vt(self.0, 10));
            let flag = match state {
                TbState::None => 0,
                TbState::Normal => 2,
                TbState::Error => 4,
                TbState::Paused => 8,
            };
            set_state(self.0, hwnd, flag);
            if state != TbState::None {
                set_value(self.0, hwnd, (ratio.clamp(0.0, 1.0) * 1000.0) as u64, 1000);
            }
        }
    }
}

impl Drop for Taskbar {
    fn drop(&mut self) {
        unsafe { release(self.0) };
    }
}

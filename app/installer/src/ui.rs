//! Окно установщика: рисуем сами (tiny-skia), показываем через слой с прозрачностью. Без WebView и без стандартных элементов.

use crate::engine::{self, Config, Ctx, Fail, Phase, Stage};
use crate::i18n::{self, t};
use crate::payload::Payload;
use crate::plan::{self, Eta, FolderProblem};
use crate::sys::{self, TbState, Taskbar};
use crate::text::{Fonts, Weight};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Instant;
use tiny_skia::{FillRule, Paint, Path as SkPath, PathBuilder, Pixmap, PixmapPaint, Stroke, StrokeDash, Transform};
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::UI::HiDpi::*;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

const CARD_W: f32 = 760.0;
const CARD_H: f32 = 460.0;
const M: f32 = 40.0; // поле под тень
const BLUE: [u8; 4] = [0x2b, 0x3f, 0xe0, 255];
const WHITE: [u8; 4] = [255, 255, 255, 255];
const SOFT: [u8; 4] = [0xdf, 0xe3, 0xff, 255];
const DIM: [u8; 4] = [0xc3, 0xcb, 0xff, 255];
const INK: [u8; 4] = [0x16, 0x20, 0x6f, 255];
const WARN: [u8; 4] = [0xff, 0xd0, 0xc6, 255];
const AMBER: [u8; 4] = [255, 214, 120, 255];
const WM_MOUSELEAVE: u32 = 0x02A3;
const WM_STATUS: u32 = WM_APP + 1;
const TIMER_ANIM: usize = 1;
static PENDING: AtomicBool = AtomicBool::new(false);
static EXIT_CODE: std::sync::atomic::AtomicI32 = std::sync::atomic::AtomicI32::new(1);

fn set_exit(c: i32) {
    EXIT_CODE.store(c, Ordering::SeqCst);
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Id {
    Install,
    Folder,
    Change,
    Desktop,
    Open,
    Close,
    Retry,
    Cancel,
    OtherFolder,
    Min,
    X,
}

#[derive(Clone, Copy)]
struct Ctl {
    id: Id,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
}

#[derive(Clone, PartialEq, Debug)]
enum Screen {
    Welcome,
    Installing,
    Cancelling,
    WaitClose,
    Done,
    Error(Fail),
}

pub struct Params {
    pub payload: Payload,
    pub src: PathBuf,
    pub dir: PathBuf,
    /// Версия уже стоящей программы, если это обновление.
    pub update_from: Option<String>,
    pub desktop_default: bool,
    pub demo: Option<String>,
}

struct Dib {
    dc: HDC,
    bmp: HBITMAP,
    bits: *mut u8,
    w: i32,
    h: i32,
}

struct App {
    hwnd: HWND,
    p: Params,
    fonts: Fonts,
    scale: f32,
    ru: bool,
    motion: bool,
    screen: Screen,
    panel: bool,
    dir: PathBuf,
    desktop: bool,
    folder_problem: Option<FolderProblem>,
    free: Option<u64>,
    need: u64,
    ctx: Option<Ctx>,
    worker: Option<std::thread::JoinHandle<()>>,
    shown: f32,
    target: f32,
    stage: Stage,
    last_tick: Instant,
    t0: Instant,
    eta: Eta,
    ctls: Vec<Ctl>,
    hover: Option<Id>,
    pressed: Option<Id>,
    focus: Option<Id>,
    show_focus: bool,
    noclose: bool,
    tracking: bool,
    dib: Option<Dib>,
    pm: Pixmap,
    shadow: Option<(i32, Pixmap)>,
    taskbar: Option<Taskbar>,
    tb_last: (u8, u32),
    title: String,
    demo_eta: bool,
    shift: bool,
}

pub fn run(p: Params) -> i32 {
    unsafe {
        sys::com_init();
        let hinst = GetModuleHandleW(null());
        let cls = sys::wide("ProvenumSetupWindow");
        let wc = WNDCLASSEXW {
            cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
            style: CS_DBLCLKS,
            lpfnWndProc: Some(wndproc),
            cbClsExtra: 0,
            cbWndExtra: 0,
            hInstance: hinst,
            hIcon: LoadIconW(hinst, 1 as *const u16),
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            hbrBackground: null_mut(),
            lpszMenuName: null(),
            lpszClassName: cls.as_ptr(),
            hIconSm: LoadIconW(hinst, 1 as *const u16),
        };
        RegisterClassExW(&wc);
        // монитор под курсором и его масштаб
        let mut pt = POINT { x: 0, y: 0 };
        GetCursorPos(&mut pt);
        let mon = MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST);
        let (mut dx, mut dy) = (96u32, 96u32);
        GetDpiForMonitor(mon, MDT_EFFECTIVE_DPI, &mut dx, &mut dy);
        let mut scale = dx as f32 / 96.0;
        if let Some(v) = std::env::var("PROVENUM_INSTALLER_SCALE").ok().and_then(|v| v.parse::<f32>().ok()) {
            scale = v.clamp(0.75, 4.0);
        }
        let mut mi: MONITORINFO = std::mem::zeroed();
        mi.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        GetMonitorInfoW(mon, &mut mi);
        let (w, h) = (((CARD_W + 2.0 * M) * scale).round() as i32, ((CARD_H + 2.0 * M) * scale).round() as i32);
        let wa = mi.rcWork;
        let x = wa.left + ((wa.right - wa.left) - w) / 2;
        let y = wa.top + ((wa.bottom - wa.top) - h) / 2;
        let ru = sys::is_russian();
        let dir = p.dir.clone();
        let desktop = p.desktop_default;
        let mut app = Box::new(App {
            hwnd: null_mut(),
            fonts: Fonts::new(),
            scale,
            ru,
            motion: sys::motion_allowed(),
            screen: Screen::Welcome,
            panel: false,
            dir,
            desktop,
            folder_problem: None,
            free: None,
            need: 0,
            ctx: None,
            worker: None,
            shown: 0.0,
            target: 0.0,
            stage: Stage::Check,
            last_tick: Instant::now(),
            t0: Instant::now(),
            eta: Eta::default(),
            ctls: vec![],
            hover: None,
            pressed: None,
            focus: None,
            show_focus: false,
            noclose: false,
            tracking: false,
            dib: None,
            pm: Pixmap::new(w as u32, h as u32).unwrap(),
            shadow: None,
            taskbar: None,
            tb_last: (255, 0),
            title: String::new(),
            demo_eta: false,
            shift: false,
            p,
        });
        app.recheck_folder();
        let title = sys::wide(format!("{} — {}", app.p.payload.meta.product, t(ru, "Установка", "Setup")));
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_APPWINDOW,
            cls.as_ptr(),
            title.as_ptr(),
            WS_POPUP | WS_MINIMIZEBOX | WS_SYSMENU,
            x,
            y,
            w,
            h,
            null_mut(),
            null_mut(),
            hinst,
            &mut *app as *mut App as *const std::ffi::c_void,
        );
        if hwnd.is_null() {
            return plan::code::FAILED;
        }
        app.hwnd = hwnd;
        if let Some(d) = app.p.demo.clone() {
            app.apply_demo(&d);
        }
        app.update_title();
        app.render();
        ShowWindow(hwnd, SW_SHOW);
        SetForegroundWindow(hwnd);
        app.taskbar = Taskbar::new();
        app.sync_taskbar();
        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if let Some(w) = app.worker.take() {
            let _ = w.join();
        }
        EXIT_CODE.load(Ordering::SeqCst)
    }
}

unsafe fn app_of<'a>(hwnd: HWND) -> Option<&'a mut App> {
    let p = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut App;
    if p.is_null() { None } else { Some(&mut *p) }
}

fn lo(l: LPARAM) -> i32 {
    (l & 0xffff) as i16 as i32
}
fn hi(l: LPARAM) -> i32 {
    ((l >> 16) & 0xffff) as i16 as i32
}

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if msg == WM_NCCREATE {
        let cs = lp as *const CREATESTRUCTW;
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, (*cs).lpCreateParams as isize);
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
    let Some(app) = app_of(hwnd) else { return DefWindowProcW(hwnd, msg, wp, lp) };
    match msg {
        WM_NCHITTEST => {
            let mut pt = POINT { x: lo(lp), y: hi(lp) };
            ScreenToClient(hwnd, &mut pt);
            let (cx, cy) = app.to_card(pt.x, pt.y);
            if !(0.0..CARD_W).contains(&cx) || !(0.0..CARD_H).contains(&cy) {
                return HTTRANSPARENT as LRESULT;
            }
            if app.ctl_at(cx, cy).is_some() { HTCLIENT as LRESULT } else { HTCAPTION as LRESULT }
        }
        WM_MOUSEMOVE => {
            let (cx, cy) = app.to_card(lo(lp), hi(lp));
            let h = app.ctl_at(cx, cy);
            if !app.tracking {
                let mut te = TRACKMOUSEEVENT { cbSize: std::mem::size_of::<TRACKMOUSEEVENT>() as u32, dwFlags: TME_LEAVE, hwndTrack: hwnd, dwHoverTime: 0 };
                TrackMouseEvent(&mut te);
                app.tracking = true;
            }
            if h != app.hover {
                app.hover = h;
                app.render();
            }
            0
        }
        WM_MOUSELEAVE => {
            app.tracking = false;
            if app.hover.is_some() {
                app.hover = None;
                app.render();
            }
            0
        }
        WM_SETCURSOR => {
            if (lp & 0xffff) as u32 == HTCLIENT {
                SetCursor(LoadCursorW(null_mut(), if app.hover.is_some() { IDC_HAND } else { IDC_ARROW }));
                return 1;
            }
            DefWindowProcW(hwnd, msg, wp, lp)
        }
        WM_LBUTTONDOWN => {
            let (cx, cy) = app.to_card(lo(lp), hi(lp));
            app.pressed = app.ctl_at(cx, cy);
            app.show_focus = false;
            if app.pressed.is_some() {
                SetCapture(hwnd);
            }
            app.render();
            0
        }
        WM_LBUTTONUP => {
            ReleaseCapture();
            let (cx, cy) = app.to_card(lo(lp), hi(lp));
            let up = app.ctl_at(cx, cy);
            let down = app.pressed.take();
            app.render();
            if down.is_some() && down == up {
                app.activate(down.unwrap());
            }
            0
        }
        WM_KEYDOWN => {
            app.key(wp as u32);
            0
        }
        WM_KEYUP => {
            if wp as u16 == VK_SHIFT {
                app.shift = false;
            }
            0
        }
        WM_TIMER => {
            if wp == TIMER_ANIM {
                app.tick();
            }
            0
        }
        WM_STATUS => {
            PENDING.store(false, Ordering::SeqCst);
            app.on_status();
            0
        }
        WM_DPICHANGED => {
            let r = *(lp as *const RECT);
            app.scale = (wp & 0xffff) as f32 / 96.0;
            SetWindowPos(hwnd, null_mut(), r.left, r.top, r.right - r.left, r.bottom - r.top, SWP_NOZORDER | SWP_NOACTIVATE);
            app.shadow = None;
            app.render();
            0
        }
        WM_ERASEBKGND => 1,
        WM_CLOSE => {
            app.request_close();
            0
        }
        WM_SYSCOMMAND => {
            if (wp & 0xfff0) as u32 == SC_CLOSE {
                app.request_close();
                return 0;
            }
            DefWindowProcW(hwnd, msg, wp, lp)
        }
        WM_DESTROY => {
            PostQuitMessage(0);
            0
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

// ---------------------------------------------------------------- рисование

fn rrect(x: f32, y: f32, w: f32, h: f32, r: f32) -> Option<SkPath> {
    let k = 0.5523 * r;
    let mut b = PathBuilder::new();
    b.move_to(x + r, y);
    b.line_to(x + w - r, y);
    b.cubic_to(x + w - r + k, y, x + w, y + r - k, x + w, y + r);
    b.line_to(x + w, y + h - r);
    b.cubic_to(x + w, y + h - r + k, x + w - r + k, y + h, x + w - r, y + h);
    b.line_to(x + r, y + h);
    b.cubic_to(x + r - k, y + h, x, y + h - r + k, x, y + h - r);
    b.line_to(x, y + r);
    b.cubic_to(x, y + r - k, x + r - k, y, x + r, y);
    b.close();
    b.finish()
}

fn paint_of(c: [u8; 4]) -> Paint<'static> {
    let mut p = Paint::default();
    p.set_color_rgba8(c[0], c[1], c[2], c[3]);
    p.anti_alias = true;
    p
}

/// Контур значка Provenum в координатах макета (viewBox 10 4 42 57) и его длина.
fn logo_path() -> (SkPath, f32) {
    let mut b = PathBuilder::new();
    b.move_to(18.0, 41.0);
    b.line_to(18.0, 10.5);
    b.line_to(33.5, 10.5);
    let (cx, cy, r) = (33.5f32, 23.5f32, 13.0f32);
    let k = 0.5523 * r;
    b.cubic_to(cx + k, cy - r, cx + r, cy - k, cx + r, cy);
    b.cubic_to(cx + r, cy + k, cx + k, cy + r, cx, cy + r);
    b.line_to(29.0, 36.5);
    (b.finish().unwrap(), 30.5 + 15.5 + std::f32::consts::PI * 13.0 + 4.5)
}

impl App {
    fn to_card(&self, px: i32, py: i32) -> (f32, f32) {
        (px as f32 / self.scale - M, py as f32 / self.scale - M)
    }

    fn ctl_at(&self, x: f32, y: f32) -> Option<Id> {
        self.ctls.iter().rev().find(|c| x >= c.x && x < c.x + c.w && y >= c.y && y < c.y + c.h).map(|c| c.id)
    }

    fn tr(&self, a: &str, b: &str) -> String {
        t(self.ru, a, b)
    }

    fn product(&self) -> String {
        self.p.payload.meta.product.clone()
    }

    // ----- состояние

    fn recheck_folder(&mut self) {
        self.folder_problem = None;
        self.free = None;
        let meta = &self.p.payload.meta;
        match plan::check_path_text(&self.dir.to_string_lossy()) {
            Err(e) => self.folder_problem = Some(e),
            Ok(d) => {
                self.free = sys::free_space(&d);
                let same = sys::volume_of(&d) == sys::volume_of(&std::env::temp_dir());
                let (a, b) = plan::space_needed(meta.installed_bytes, self.p.payload.nsis_len, same);
                self.need = a.max(b);
                // запись проверяем сразу, но ничего не оставляем
                match plan::probe_folder(&d) {
                    Ok(created) => plan::remove_created(&created),
                    Err(e) => self.folder_problem = Some(e),
                }
            }
        }
    }

    fn space_short(&self) -> bool {
        matches!(self.free, Some(f) if f < self.need) && self.p.update_from.is_none()
    }

    fn apply_demo(&mut self, d: &str) {
        let (name, arg) = d.split_once(':').unwrap_or((d, ""));
        let pct = arg.parse::<f32>().unwrap_or(62.0) / 100.0;
        match name {
            "panel" => self.panel = true,
            "panel-bad" => {
                self.panel = true;
                self.free = Some(80 << 20);
            }
            "install" | "eta" | "noclose" => {
                self.screen = Screen::Installing;
                self.shown = pct;
                self.target = pct;
                self.stage = if pct < 0.08 { Stage::Unpack } else if pct > 0.95 { Stage::Finish } else { Stage::Core };
                self.demo_eta = name == "eta";
                self.noclose = name == "noclose";
            }
            "wait" => self.screen = Screen::WaitClose,
            "done" => self.screen = Screen::Done,
            "space" => self.screen = Screen::Error(Fail::NoSpace { need: 260 << 20, have: 120 << 20 }),
            "corrupt" => self.screen = Screen::Error(Fail::Corrupt),
            "nsis" => self.screen = Screen::Error(Fail::Nsis(2)),
            "access" => self.screen = Screen::Error(Fail::NoAccess),
            "downgrade" => self.screen = Screen::Error(Fail::Downgrade("0.9.0".into())),
            _ => {}
        }
        if let Some(f) = self.focus_demo(name) {
            self.focus = Some(f);
            self.show_focus = true;
        }
    }

    fn focus_demo(&self, name: &str) -> Option<Id> {
        match name {
            "focus" => Some(Id::Install),
            _ => None,
        }
    }

    fn update_title(&mut self) {
        let prod = self.product();
        let s = match &self.screen {
            Screen::Welcome => self.tr("Установка", "Setup"),
            Screen::Installing => format!("{} {} %, {}", self.tr("Идёт установка:", "Installing:"), self.percent(), i18n::stage(self.ru, self.stage)),
            Screen::Cancelling => self.tr("Отменяю", "Cancelling"),
            Screen::WaitClose => self.tr("Закройте программу", "Close the program"),
            Screen::Done => self.tr("Готово", "Done"),
            Screen::Error(f) => i18n::fail_text(self.ru, f).0,
        };
        let title = format!("{prod} — {s}");
        if title != self.title {
            self.title = title;
            unsafe { SetWindowTextW(self.hwnd, sys::wide(&self.title).as_ptr()) };
        }
    }

    fn percent(&self) -> u32 {
        let p = (self.shown * 100.0).floor().clamp(0.0, 100.0) as u32;
        if matches!(self.screen, Screen::Done) { 100 } else { p.min(99) }
    }

    fn sync_taskbar(&mut self) {
        let Some(tb) = &self.taskbar else { return };
        let (st, v) = match &self.screen {
            Screen::Installing | Screen::Cancelling => (TbState::Normal, self.shown),
            Screen::WaitClose => (TbState::Paused, 1.0),
            Screen::Error(_) => (TbState::Error, 1.0),
            _ => (TbState::None, 0.0),
        };
        let key = (st as u8, (v * 1000.0) as u32);
        if key != self.tb_last {
            self.tb_last = key;
            tb.set(self.hwnd, st, v);
        }
    }

    fn start(&mut self) {
        if let Some(w) = self.worker.take() {
            let _ = w.join();
        }
        let hwnd = self.hwnd as usize;
        let notify: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
            if !PENDING.swap(true, Ordering::SeqCst) {
                unsafe { PostMessageW(hwnd as HWND, WM_STATUS, 0, 0) };
            }
        });
        let ctx = Ctx::new(notify);
        let cfg = Config {
            payload: self.p.payload.clone(),
            src: self.p.src.clone(),
            dir: self.dir.clone(),
            desktop_shortcut: self.desktop,
            passthrough: vec![],
            wait_for_close: true,
        };
        let c2 = ctx.clone();
        self.worker = Some(std::thread::spawn(move || {
            let _ = engine::run(&cfg, &c2);
        }));
        self.ctx = Some(ctx);
        self.screen = Screen::Installing;
        self.shown = 0.0;
        self.target = 0.0;
        self.stage = Stage::Check;
        self.eta = Eta::default();
        self.t0 = Instant::now();
        self.noclose = false;
        self.focus = None;
        self.panel = false;
        self.update_title();
        self.render();
    }

    fn on_status(&mut self) {
        let Some(ctx) = self.ctx.clone() else { return };
        let s = ctx.snapshot();
        if self.screen == Screen::Cancelling && s.phase != Phase::Failed {
            return;
        }
        self.stage = s.stage;
        self.target = s.progress.max(self.target);
        match s.phase {
            Phase::WaitClose => self.screen = Screen::WaitClose,
            Phase::Checking | Phase::Unpacking | Phase::Installing => {
                if self.screen != Screen::Cancelling {
                    self.screen = Screen::Installing;
                }
                if s.phase != Phase::Checking {
                    self.eta.push(self.t0.elapsed().as_secs_f64(), self.target);
                }
            }
            Phase::Done => {
                self.target = 1.0;
                self.shown = 1.0;
                self.screen = Screen::Done;
                self.focus = Some(Id::Open);
                set_exit(0);
            }
            Phase::Failed => match s.fail {
                Some(Fail::Cancelled) => unsafe {
                    set_exit(plan::code::CANCELLED);
                    DestroyWindow(self.hwnd);
                    return;
                },
                Some(f) => {
                    set_exit(f.exit_code());
                    self.screen = Screen::Error(f);
                    self.focus = Some(Id::Retry);
                }
                None => {}
            },
            Phase::Idle => {}
        }
        if self.motion && self.target > self.shown && self.screen == Screen::Installing {
            self.start_anim();
        } else if self.screen != Screen::Installing || !self.motion {
            self.shown = self.target.max(self.shown);
        }
        self.update_title();
        self.sync_taskbar();
        self.render();
    }

    fn start_anim(&mut self) {
        self.last_tick = Instant::now();
        unsafe { SetTimer(self.hwnd, TIMER_ANIM, 16, None) };
    }

    fn tick(&mut self) {
        let now = Instant::now();
        let dt = (now - self.last_tick).as_secs_f32().min(0.1);
        self.last_tick = now;
        let n = plan::ease(self.shown, self.target, dt);
        let moved = n != self.shown;
        self.shown = n;
        if self.shown >= self.target || self.screen != Screen::Installing {
            unsafe { KillTimer(self.hwnd, TIMER_ANIM) };
        }
        if moved {
            self.update_title();
            self.sync_taskbar();
            self.render();
        }
    }

    fn request_close(&mut self) {
        match self.screen.clone() {
            Screen::Installing | Screen::WaitClose | Screen::Cancelling => {
                let phase = self.ctx.as_ref().map(|c| c.snapshot().phase);
                if phase == Some(Phase::Installing) {
                    self.noclose = true;
                    self.render();
                    unsafe { ShowWindow(self.hwnd, SW_MINIMIZE) };
                } else if let Some(c) = &self.ctx {
                    c.cancel.store(true, Ordering::SeqCst);
                    self.screen = Screen::Cancelling;
                    self.update_title();
                    self.render();
                } else {
                    unsafe { DestroyWindow(self.hwnd) };
                }
            }
            Screen::Welcome => unsafe {
                set_exit(plan::code::CANCELLED);
                DestroyWindow(self.hwnd);
            },
            _ => unsafe {
                DestroyWindow(self.hwnd);
            },
        }
    }

    // ----- ввод

    fn focusable(&self) -> Vec<Id> {
        self.ctls.iter().map(|c| c.id).filter(|i| !matches!(i, Id::Min | Id::X)).collect()
    }

    fn key(&mut self, vk: u32) {
        if vk as u16 == VK_SHIFT {
            self.shift = true;
            return;
        }
        let shift = self.shift || unsafe { GetKeyState(VK_SHIFT as i32) } < 0;
        match vk as u16 {
            VK_TAB => {
                let f = self.focusable();
                if f.is_empty() {
                    return;
                }
                let cur = self.focus.and_then(|c| f.iter().position(|&x| x == c));
                let n = match (cur, shift) {
                    (None, false) => 0,
                    (None, true) => f.len() - 1,
                    (Some(i), false) => (i + 1) % f.len(),
                    (Some(i), true) => (i + f.len() - 1) % f.len(),
                };
                self.focus = Some(f[n]);
                self.show_focus = true;
                self.render();
            }
            VK_RETURN | VK_SPACE => {
                let target = self.focus.or_else(|| self.default_id());
                if let Some(id) = target {
                    self.activate(id);
                }
            }
            VK_ESCAPE => {
                if self.screen == Screen::Welcome && self.panel {
                    self.panel = false;
                    self.focus = None;
                    self.render();
                } else {
                    self.request_close();
                }
            }
            _ => {}
        }
    }

    fn default_id(&self) -> Option<Id> {
        match self.screen {
            Screen::Welcome => Some(Id::Install),
            Screen::Done => Some(Id::Open),
            Screen::Error(_) => Some(Id::Retry),
            _ => None,
        }
    }

    fn activate(&mut self, id: Id) {
        match id {
            Id::Install | Id::Retry => {
                if id == Id::Install && (self.folder_problem.is_some() || self.space_short()) {
                    self.panel = true;
                    self.render();
                } else if let Screen::Error(f) = &self.screen {
                    if matches!(f, Fail::Downgrade(_)) {
                        return;
                    }
                    self.recheck_folder();
                    self.start();
                } else {
                    self.start();
                }
            }
            Id::Folder => {
                self.panel = !self.panel;
                self.focus = Some(Id::Folder);
                self.render();
            }
            Id::Change => {
                let title = self.tr("Куда установить", "Install to");
                let init = self.dir.parent().map(Path::to_path_buf);
                if let Some(p) = sys::pick_folder(self.hwnd, &title, init.as_deref().or(Some(&self.dir))) {
                    self.dir = plan::install_dir_from_pick(&p, &self.p.payload.meta.product);
                    self.recheck_folder();
                    self.render();
                }
            }
            Id::Desktop => {
                self.desktop = !self.desktop;
                self.render();
            }
            Id::OtherFolder => {
                self.screen = Screen::Welcome;
                self.panel = true;
                self.recheck_folder();
                self.focus = Some(Id::Change);
                self.update_title();
                self.render();
            }
            Id::Open => {
                let exe = self.dir.join(&self.p.payload.meta.exe);
                let _ = std::process::Command::new(&exe).current_dir(&self.dir).spawn();
                unsafe { DestroyWindow(self.hwnd) };
            }
            Id::Close | Id::Cancel | Id::X => self.request_close(),
            Id::Min => unsafe {
                ShowWindow(self.hwnd, SW_MINIMIZE);
            },
        }
    }

    // ----- кадр

    fn render(&mut self) {
        let s = self.scale;
        let (w, h) = (((CARD_W + 2.0 * M) * s).round() as u32, ((CARD_H + 2.0 * M) * s).round() as u32);
        if self.pm.width() != w || self.pm.height() != h {
            self.pm = Pixmap::new(w, h).unwrap();
        }
        self.pm.fill(tiny_skia::Color::TRANSPARENT);
        self.draw_shadow();
        self.ctls.clear();
        self.draw_card();
        self.present();
    }

    fn draw_shadow(&mut self) {
        let key = (self.scale * 100.0) as i32;
        if self.shadow.as_ref().map_or(true, |(k, p)| *k != key || p.width() != self.pm.width()) {
            let mut sp = Pixmap::new(self.pm.width(), self.pm.height()).unwrap();
            let s = self.scale;
            let n = 26;
            for i in 0..n {
                let grow = (n - i) as f32;
                let a = 0.020 + 0.0004 * i as f32;
                if let Some(p) = rrect((M - grow) * s, (M + 12.0 - grow) * s, (CARD_W + 2.0 * grow) * s, (CARD_H + 2.0 * grow) * s, (12.0 + grow) * s) {
                    sp.fill_path(&p, &paint_of([0, 0, 0, (a * 255.0) as u8]), FillRule::Winding, Transform::identity(), None);
                }
            }
            self.shadow = Some((key, sp));
        }
        let (_, sp) = self.shadow.as_ref().unwrap();
        self.pm.draw_pixmap(0, 0, sp.as_ref(), &PixmapPaint::default(), Transform::identity(), None);
    }

    fn rect(&mut self, x: f32, y: f32, w: f32, h: f32, r: f32, c: [u8; 4]) {
        let s = self.scale;
        if let Some(p) = rrect((M + x) * s, (M + y) * s, w * s, h * s, r * s) {
            self.pm.fill_path(&p, &paint_of(c), FillRule::Winding, Transform::identity(), None);
        }
    }

    fn outline(&mut self, x: f32, y: f32, w: f32, h: f32, r: f32, c: [u8; 4], width: f32) {
        let s = self.scale;
        if let Some(p) = rrect((M + x) * s, (M + y) * s, w * s, h * s, r * s) {
            let st = Stroke { width: width * s, ..Stroke::default() };
            self.pm.stroke_path(&p, &paint_of(c), &st, Transform::identity(), None);
        }
    }

    /// Строка в координатах карточки; `top` и `lh` как в вёрстке. Возвращает ширину.
    fn text(&mut self, w: Weight, size: f32, track: f32, c: [u8; 4], x: f32, top: f32, lh: f32, s: &str) -> f32 {
        let b = self.fonts.baseline(w, size, lh, top);
        let sc = self.scale;
        self.fonts.draw(&mut self.pm, w, size * sc, track, c, (M + x) * sc, (M + b) * sc, s) / sc
    }

    fn tw(&self, w: Weight, size: f32, track: f32, s: &str) -> f32 {
        self.fonts.width(w, size * self.scale, track, s) / self.scale
    }

    fn paragraph(&mut self, size: f32, lh: f32, c: [u8; 4], x: f32, top: f32, maxw: f32, s: &str) -> f32 {
        let lines = self.fonts.wrap(Weight::Regular, size * self.scale, s, maxw * self.scale);
        let mut y = top;
        for l in &lines {
            self.text(Weight::Regular, size, 0.0, c, x, y, lh, l);
            y += lh;
        }
        y
    }

    fn logo(&mut self, p: Option<f32>, dot: [u8; 4]) {
        let s = self.scale;
        let k = 352.0 / 57.0;
        let x0 = CARD_W - 62.0 - 42.0 * k;
        let y0 = 56.0;
        let tf = Transform::from_row(k * s, 0.0, 0.0, k * s, (M + x0 - 10.0 * k) * s, (M + y0 - 4.0 * k) * s);
        let (path, len) = logo_path();
        let faint = paint_of([255, 255, 255, 0x22]);
        let st = Stroke { width: 9.0, ..Stroke::default() };
        self.pm.stroke_path(&path, &faint, &st, tf, None);
        if let Some(p) = p {
            if p >= 0.999 {
                self.pm.stroke_path(&path, &paint_of(WHITE), &st, tf, None);
            } else if p > 0.001 {
                let mut st2 = st.clone();
                st2.dash = StrokeDash::new(vec![len * p, 1000.0], 0.0);
                self.pm.stroke_path(&path, &paint_of(WHITE), &st2, tf, None);
            }
        }
        let mut b = PathBuilder::new();
        b.push_circle(18.0, 52.5, 6.5);
        if let Some(c) = b.finish() {
            self.pm.fill_path(&c, &paint_of(dot), FillRule::Winding, tf, None);
        }
    }

    fn button(&mut self, id: Id, label: &str, x: f32, y: f32, primary: bool) -> f32 {
        let hover = self.hover == Some(id);
        let down = self.pressed == Some(id) && hover;
        if primary {
            let w = self.tw(Weight::Semibold, 15.0, 0.0, label) + 48.0;
            let bg = if down { [0xd5, 0xdb, 0xff, 255] } else if hover { [0xee, 0xf0, 0xff, 255] } else { WHITE };
            self.rect(x, y, w, 42.0, 9.0, bg);
            self.text(Weight::Semibold, 15.0, 0.0, INK, x + 24.0, y, 42.0, label);
            self.ctls.push(Ctl { id, x, y, w, h: 42.0 });
            self.focus_ring(id, x, y, w, 42.0, 9.0);
            w
        } else {
            let tw = self.tw(Weight::Regular, 13.0, 0.0, label);
            let w = tw + 12.0;
            let c = if hover { WHITE } else { SOFT };
            self.text(Weight::Regular, 13.0, 0.0, c, x + 6.0, y, 42.0, label);
            if hover || down {
                self.rect(x + 6.0, y + 27.0, tw, 1.0, 0.0, [c[0], c[1], c[2], 200]);
            }
            self.ctls.push(Ctl { id, x, y, w, h: 42.0 });
            self.focus_ring(id, x, y + 6.0, w, 30.0, 8.0);
            w
        }
    }

    fn focus_ring(&mut self, id: Id, x: f32, y: f32, w: f32, h: f32, r: f32) {
        if self.show_focus && self.focus == Some(id) {
            self.outline(x - 3.0, y - 3.0, w + 6.0, h + 6.0, r + 3.0, [255, 255, 255, 235], 2.0);
        }
    }

    fn draw_card(&mut self) {
        self.rect(0.0, 0.0, CARD_W, CARD_H, 12.0, BLUE);
        self.outline(0.5, 0.5, CARD_W - 1.0, CARD_H - 1.0, 11.5, [255, 255, 255, 26], 1.0);
        let screen = self.screen.clone();
        let (cx, cw) = (40.0, 350.0);
        match screen {
            Screen::Welcome => {
                self.logo(None, WHITE);
                let prod = self.product();
                self.text(Weight::Semibold, 44.0, -0.035, WHITE, cx, 40.0, 46.0, &prod);
                if !self.panel {
                    let tag = self.tr("У каждого числа есть источник. Программа для анализа файлов и баз данных на вашем компьютере.", "Every number has a source. A program for analysing files and databases on your computer.");
                    self.paragraph(14.0, 21.0, SOFT, cx, 98.0, cw, &tag);
                } else {
                    self.draw_panel(cx, 98.0, cw);
                }
                let update = self.p.update_from.clone();
                let label = if update.is_some() { self.tr("Обновить", "Update") } else { self.tr("Установить", "Install") };
                let w = self.button(Id::Install, &label, cx, 326.0, true);
                let fl = if self.panel { self.tr("Назад", "Back") } else { self.tr("Папка и ярлыки", "Folder and shortcuts") };
                self.button(Id::Folder, &fl, cx + w + 16.0 - 6.0, 326.0, false);
                let size = i18n::size(self.ru, self.p.payload.meta.installed_bytes);
                let ver = self.p.payload.meta.version.clone();
                let ru = self.ru;
                let info = match &update {
                    Some(old) if !old.is_empty() => t(ru, &format!("Обновление с версии {old} до {ver}. Займёт {size}.\nПроекты и настройки сохранятся."), &format!("Updating from {old} to {ver}. Takes {size}.\nProjects and settings are kept.")),
                    Some(_) => t(ru, &format!("Версия {ver}. Займёт {size}.\nПроекты и настройки сохранятся."), &format!("Version {ver}. Takes {size}.\nProjects and settings are kept.")),
                    None => t(ru, &format!("Версия {ver}. Займёт {size}.\nПрава администратора не нужны."), &format!("Version {ver}. Takes {size}.\nAdministrator rights are not needed.")),
                };
                self.paragraph(12.0, 21.0, DIM, cx, 382.0, 380.0, &info);
            }
            Screen::Installing | Screen::Cancelling => {
                self.logo(Some(self.shown), WHITE);
                let pct = format!("{} %", self.percent());
                self.text(Weight::Semibold, 72.0, -0.05, WHITE, cx, 40.0, 72.0, &pct);
                let st = if screen == Screen::Cancelling { self.tr("Отменяю и убираю за собой", "Cancelling and cleaning up") } else { i18n::stage(self.ru, self.stage) };
                self.paragraph(14.0, 21.0, SOFT, cx, 124.0, cw, &st);
                let note = if self.noclose {
                    self.tr("Прервать установку нельзя: программа осталась бы недоустановленной. Окно свёрнуто, установка идёт.", "Setup cannot be interrupted: the program would be left half-installed. The window is minimised, setup continues.")
                } else {
                    let eta = if self.demo_eta { Some(20) } else { self.eta.estimate() };
                    match eta {
                        Some(sec) if screen == Screen::Installing => {
                            let (n, min) = plan::eta_round(sec);
                            if self.ru { format!("Осталось около {n} {}. Окно можно свернуть.", if min { "мин." } else { "секунд" }) } else { format!("About {n} {} left. You can minimise the window.", if min { "min" } else { "seconds" }) }
                        }
                        _ => self.tr("Окно можно свернуть.", "You can minimise the window."),
                    }
                };
                let lines = self.fonts.wrap(Weight::Regular, 13.0 * self.scale, &note, 370.0 * self.scale);
                let mut y = 424.0 - 20.0 * lines.len() as f32;
                for l in &lines {
                    self.text(Weight::Regular, 13.0, 0.0, DIM, cx, y, 20.0, l);
                    y += 20.0;
                }
            }
            Screen::WaitClose => {
                self.logo(Some(self.shown), AMBER);
                let ti = i18n::fail_text(self.ru, &Fail::Running(vec![])).0;
                let ty = self.title_block(&ti, cx, cw);
                let tx2 = self.tr("Закройте программу, и установка продолжится сама. Я её не закрываю: в ней могут быть несохранённые изменения.", "Close the program and setup will continue by itself. I never close it: it may hold unsaved changes.");
                self.paragraph(14.0, 21.0, SOFT, cx, ty, cw, &tx2);
                let names = self.ctx.as_ref().map(|c| c.snapshot().busy_names).unwrap_or_default();
                let wait = if names.is_empty() { self.tr("Жду закрытия программы.", "Waiting for the program to close.") } else { format!("{} {}", self.tr("Жду, пока закроется:", "Waiting for it to close:"), names.join(", ")) };
                self.paragraph(13.0, 20.0, DIM, cx, 396.0, 370.0, &wait);
                let l = self.tr("Отмена", "Cancel");
                self.button(Id::Cancel, &l, cx - 6.0, 326.0, false);
            }
            Screen::Done => {
                self.logo(Some(1.0), WHITE);
                let upd = self.p.update_from.is_some();
                let l = self.tr("Готово", "Done");
                self.text(Weight::Semibold, 44.0, -0.035, WHITE, cx, 40.0, 46.0, &l);
                let p = if upd {
                    self.tr("Provenum обновлён. Проекты и настройки на месте.", "Provenum is updated. Projects and settings are in place.")
                } else {
                    self.tr("Provenum установлен. Начните с учебного проекта: он уже внутри и не требует подключений.", "Provenum is installed. Start with the sample project: it is built in and needs no connections.")
                };
                let p = p.replace("Provenum", &self.product());
                self.paragraph(14.0, 21.0, SOFT, cx, 98.0, cw, &p);
                let label = format!("{} {}", self.tr("Открыть", "Open"), self.product());
                let w = self.button(Id::Open, &label, cx, 326.0, true);
                let c = self.tr("Закрыть", "Close");
                self.button(Id::Close, &c, cx + w + 16.0 - 6.0, 326.0, false);
            }
            Screen::Error(f) => {
                self.logo(Some(self.shown), AMBER);
                let (ti, tx) = i18n::fail_text(self.ru, &f);
                let ty = self.title_block(&ti, cx, cw);
                self.paragraph(14.0, 21.0, SOFT, cx, ty, cw, &tx);
                let mut x = cx;
                let down = matches!(f, Fail::Downgrade(_));
                if !down {
                    let l = self.tr("Повторить", "Try again");
                    let w = self.button(Id::Retry, &l, x, 326.0, true);
                    x += w + 10.0;
                } else {
                    x = cx - 6.0;
                }
                if matches!(f, Fail::NoSpace { .. } | Fail::NoAccess | Fail::BadFolder(_)) {
                    let l = self.tr("Другая папка", "Another folder");
                    let w = self.button(Id::OtherFolder, &l, x, 326.0, false);
                    x += w + 4.0;
                }
                let l = self.tr("Закрыть", "Close");
                self.button(Id::Close, &l, x, 326.0, false);
            }
        }
        // кнопки окна
        for (id, x) in [(Id::Min, CARD_W - 6.0 - 72.0), (Id::X, CARD_W - 6.0 - 36.0)] {
            let hover = self.hover == Some(id);
            if hover {
                self.rect(x, 6.0, 36.0, 30.0, 6.0, [255, 255, 255, if id == Id::X { 46 } else { 30 }]);
            }
            let c = if hover { WHITE } else { [0xcf, 0xd5, 0xff, 255] };
            let s = self.scale;
            let (px, py) = ((M + x + 18.0) * s, (M + 21.0) * s);
            let mut b = PathBuilder::new();
            if id == Id::Min {
                b.move_to(px - 5.0 * s, py);
                b.line_to(px + 5.0 * s, py);
            } else {
                b.move_to(px - 4.5 * s, py - 4.5 * s);
                b.line_to(px + 4.5 * s, py + 4.5 * s);
                b.move_to(px + 4.5 * s, py - 4.5 * s);
                b.line_to(px - 4.5 * s, py + 4.5 * s);
            }
            if let Some(p) = b.finish() {
                let st = Stroke { width: 1.1 * s.max(1.0), ..Stroke::default() };
                self.pm.stroke_path(&p, &paint_of(c), &st, Transform::identity(), None);
            }
            self.ctls.push(Ctl { id, x, y: 6.0, w: 36.0, h: 30.0 });
        }
    }

    fn title_block(&mut self, title: &str, cx: f32, cw: f32) -> f32 {
        let lines = self.fonts.wrap(Weight::Semibold, 30.0 * self.scale, title, cw * self.scale);
        let mut y = 44.0;
        for l in &lines {
            self.text(Weight::Semibold, 30.0, -0.03, WHITE, cx, y, 36.0, l);
            y += 36.0;
        }
        y + 8.0
    }

    fn draw_panel(&mut self, x: f32, top: f32, w: f32) {
        let fixed = self.p.update_from.is_some();
        let l = self.tr("Папка установки", "Install folder");
        self.text(Weight::Regular, 12.0, 0.0, DIM, x, top, 18.0, &l);
        let by = top + 24.0;
        self.rect(x, by, w, 44.0, 9.0, [255, 255, 255, 30]);
        let change = self.tr("Изменить…", "Change…");
        let cw = if fixed { 0.0 } else { self.tw(Weight::Semibold, 13.0, 0.0, &change) + 28.0 };
        let path = self.dir.to_string_lossy().to_string();
        let shown = self.fonts.ellipsize_middle(Weight::Regular, 13.0 * self.scale, &path, (w - 28.0 - cw) * self.scale);
        self.text(Weight::Regular, 13.0, 0.0, WHITE, x + 14.0, by, 44.0, &shown);
        if !fixed {
            let hover = self.hover == Some(Id::Change);
            let bx = x + w - cw - 4.0;
            if hover {
                self.rect(bx, by + 6.0, cw, 32.0, 7.0, [255, 255, 255, 36]);
            }
            self.text(Weight::Semibold, 13.0, 0.0, WHITE, bx + 14.0, by, 44.0, &change);
            self.ctls.push(Ctl { id: Id::Change, x: bx, y: by + 4.0, w: cw, h: 36.0 });
            self.focus_ring(Id::Change, bx, by + 6.0, cw, 32.0, 7.0);
        }
        // строка о месте или о проблеме
        let ly = by + 52.0;
        let ru = self.ru;
        let (msg, bad) = if let Some(p) = &self.folder_problem {
            (i18n::folder_problem(ru, p), true)
        } else if self.space_short() {
            let have = self.free.unwrap_or(0);
            (t(ru, &format!("Не хватает места: нужно {}, свободно {}.", i18n::size(true, self.need), i18n::size(true, have)), &format!("Not enough space: needs {}, {} free.", i18n::size(false, self.need), i18n::size(false, have))), true)
        } else if let Some(f) = self.free {
            (t(ru, &format!("Свободно на диске: {}", i18n::size(true, f)), &format!("Free on this drive: {}", i18n::size(false, f))), false)
        } else {
            (String::new(), false)
        };
        let end = self.paragraph(12.0, 18.0, if bad { WARN } else { DIM }, x, ly, w, &msg);
        if fixed {
            let n = self.tr("Это прежняя папка: проекты и настройки в ней сохранятся.", "This is the previous folder: projects and settings stay.");
            self.paragraph(12.0, 18.0, DIM, x, end + 2.0, w, &n);
        }
        // ярлык на рабочем столе
        let cy = top + 136.0;
        let on = self.desktop;
        let hover = self.hover == Some(Id::Desktop);
        let lab = self.tr("Ярлык на рабочем столе", "Desktop shortcut");
        let lw = self.tw(Weight::Regular, 14.0, 0.0, &lab);
        self.rect(x, cy + 2.0, 22.0, 22.0, 6.0, if on { WHITE } else { [255, 255, 255, if hover { 60 } else { 36 }] });
        if on {
            let s = self.scale;
            let mut b = PathBuilder::new();
            b.move_to((M + x + 6.0) * s, (M + cy + 13.5) * s);
            b.line_to((M + x + 9.5) * s, (M + cy + 17.0) * s);
            b.line_to((M + x + 16.5) * s, (M + cy + 9.0) * s);
            if let Some(p) = b.finish() {
                let st = Stroke { width: 2.2 * s, line_cap: tiny_skia::LineCap::Round, line_join: tiny_skia::LineJoin::Round, ..Stroke::default() };
                self.pm.stroke_path(&p, &paint_of(BLUE), &st, Transform::identity(), None);
            }
        }
        self.text(Weight::Regular, 14.0, 0.0, WHITE, x + 34.0, cy, 26.0, &lab);
        self.ctls.push(Ctl { id: Id::Desktop, x, y: cy, w: 34.0 + lw + 6.0, h: 26.0 });
        self.focus_ring(Id::Desktop, x, cy + 2.0, 34.0 + lw + 2.0, 22.0, 7.0);
    }

    fn present(&mut self) {
        unsafe {
            let (w, h) = (self.pm.width() as i32, self.pm.height() as i32);
            if self.dib.as_ref().map_or(true, |d| d.w != w || d.h != h) {
                if let Some(d) = self.dib.take() {
                    DeleteObject(d.bmp);
                    DeleteDC(d.dc);
                }
                let screen = GetDC(null_mut());
                let dc = CreateCompatibleDC(screen);
                let mut bi: BITMAPINFO = std::mem::zeroed();
                bi.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
                bi.bmiHeader.biWidth = w;
                bi.bmiHeader.biHeight = -h;
                bi.bmiHeader.biPlanes = 1;
                bi.bmiHeader.biBitCount = 32;
                bi.bmiHeader.biCompression = BI_RGB;
                let mut bits: *mut std::ffi::c_void = null_mut();
                let bmp = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
                SelectObject(dc, bmp);
                ReleaseDC(null_mut(), screen);
                self.dib = Some(Dib { dc, bmp, bits: bits as *mut u8, w, h });
            }
            let d = self.dib.as_ref().unwrap();
            let dst = std::slice::from_raw_parts_mut(d.bits, (w * h * 4) as usize);
            for (o, i) in dst.chunks_exact_mut(4).zip(self.pm.data().chunks_exact(4)) {
                o[0] = i[2];
                o[1] = i[1];
                o[2] = i[0];
                o[3] = i[3];
            }
            let size = SIZE { cx: w, cy: h };
            let src = POINT { x: 0, y: 0 };
            let blend = BLENDFUNCTION { BlendOp: AC_SRC_OVER as u8, BlendFlags: 0, SourceConstantAlpha: 255, AlphaFormat: AC_SRC_ALPHA as u8 };
            UpdateLayeredWindow(self.hwnd, null_mut(), null(), &size, d.dc, &src, 0, &blend, ULW_ALPHA);
        }
    }
}

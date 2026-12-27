//! Чистая логика установщика без окна: версии, папка, место, ход, оценка времени, коды возврата.

use std::cmp::Ordering;
use std::collections::VecDeque;
use std::path::{Path, PathBuf};

/// Коды возврата. Ноль только при настоящей успешной установке.
pub mod code {
    pub const OK: i32 = 0;
    pub const FAILED: i32 = 1;
    pub const CANCELLED: i32 = 2;
    pub const CORRUPT: i32 = 10;
    pub const RUNNING: i32 = 11;
    pub const NO_SPACE: i32 = 12;
    pub const NO_ACCESS: i32 = 13;
    pub const DOWNGRADE: i32 = 14;
    pub const BAD_FOLDER: i32 = 15;
    /// NSIS вернул ошибку: код NSIS не смешиваем с нашими, он печатается в сообщении.
    pub const NSIS: i32 = 20;
}

/// Сравнение версий вида `1.2.3` (лишние части `-beta` отбрасываются). Нечисловое считается нулём.
pub fn compare_versions(a: &str, b: &str) -> Ordering {
    let parse = |s: &str| -> Vec<u64> {
        s.trim().trim_start_matches(['v', 'V']).split(['-', '+']).next().unwrap_or("").split('.').map(|x| x.parse().unwrap_or(0)).collect()
    };
    let (mut x, mut y) = (parse(a), parse(b));
    let n = x.len().max(y.len());
    x.resize(n, 0);
    y.resize(n, 0);
    x.cmp(&y)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FolderProblem {
    /// Пусто, не полный путь с буквой диска, недопустимые знаки.
    Invalid,
    TooLong,
    /// Корень диска или системная папка.
    Unsuitable,
    /// Нельзя создать папку или записать в неё.
    NoAccess,
}

const BAD_CHARS: &[char] = &['<', '>', '"', '|', '?', '*'];
/// В пакете глубина до 130 знаков; NSIS и Windows держат 260.
pub const MAX_DIR_LEN: usize = 110;

/// Проверка текста пути без обращения к диску. Только путь с буквой диска (`D:\...`).
pub fn check_path_text(s: &str) -> Result<PathBuf, FolderProblem> {
    let s = s.trim().trim_matches('"');
    let b = s.as_bytes();
    if s.is_empty() || s.contains(BAD_CHARS) || s.chars().any(|c| (c as u32) < 32) {
        return Err(FolderProblem::Invalid);
    }
    if !(b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/')) {
        return Err(FolderProblem::Invalid);
    }
    if s[2..].contains(':') {
        return Err(FolderProblem::Invalid);
    }
    let norm: String = s.replace('/', "\\");
    let trimmed = norm.trim_end_matches('\\');
    // «C:» после обрезки — корень диска
    if trimmed.len() <= 2 {
        return Err(FolderProblem::Unsuitable);
    }
    for part in trimmed[3..].split('\\') {
        if part.is_empty() || part.ends_with('.') || part.ends_with(' ') || part == "." || part == ".." {
            return Err(FolderProblem::Invalid);
        }
    }
    if trimmed.chars().count() > MAX_DIR_LEN {
        return Err(FolderProblem::TooLong);
    }
    let low = trimmed.to_lowercase();
    let win = std::env::var("SystemRoot").unwrap_or_else(|_| "C:\\Windows".into()).to_lowercase();
    if low == win || low.starts_with(&format!("{win}\\")) {
        return Err(FolderProblem::Unsuitable);
    }
    Ok(PathBuf::from(trimmed))
}

/// Что выбрано в системном окне папок → папка установки: внутри выбранной всегда своя папка продукта, чтобы
/// установка и удаление не касались чужих файлов.
pub fn install_dir_from_pick(picked: &Path, product: &str) -> PathBuf {
    let last = picked.file_name().map(|s| s.to_string_lossy().to_lowercase());
    if last.as_deref() == Some(product.to_lowercase().as_str()) {
        picked.to_path_buf()
    } else {
        picked.join(product)
    }
}

/// Сколько нужно свободно: на диске установки (с запасом 5 % и 64 МБ) и на диске временных файлов (сам NSIS и его распаковка).
pub fn space_needed(installed: u64, nsis_len: u64, same_drive: bool) -> (u64, u64) {
    let target = installed + installed / 20 + (64 << 20);
    let temp = nsis_len + (64 << 20);
    if same_drive { (target + temp, 0) } else { (target, temp) }
}

/// Проверить, что в папку можно писать, создав недостающие каталоги. Возвращает список созданных (от внешнего к внутреннему),
/// чтобы отмена могла их убрать. Пробный файл удаляется.
pub fn probe_folder(dir: &Path) -> Result<Vec<PathBuf>, FolderProblem> {
    let mut missing = Vec::new();
    let mut cur = dir.to_path_buf();
    while !cur.exists() {
        missing.push(cur.clone());
        match cur.parent() {
            Some(p) if p != cur => cur = p.to_path_buf(),
            _ => return Err(FolderProblem::NoAccess),
        }
    }
    if !cur.is_dir() {
        return Err(FolderProblem::Invalid);
    }
    missing.reverse();
    let mut created = Vec::new();
    for d in &missing {
        if std::fs::create_dir(d).is_err() {
            remove_created(&created);
            return Err(FolderProblem::NoAccess);
        }
        created.push(d.clone());
    }
    let probe = dir.join(format!(".provenum-write-test-{}", std::process::id()));
    let ok = std::fs::write(&probe, b"x").is_ok() && std::fs::remove_file(&probe).is_ok();
    if !ok {
        remove_created(&created);
        return Err(FolderProblem::NoAccess);
    }
    Ok(created)
}

/// Убрать созданные папки, пока они пусты (внутренние первыми).
pub fn remove_created(created: &[PathBuf]) {
    for d in created.iter().rev() {
        let _ = std::fs::remove_dir(d);
    }
}

// ---------------------------------------------------------------- ход

/// Доли общего хода: распаковка файла установки, работа NSIS, завершение. 100 % только после успешного выхода NSIS.
pub const UNPACK_SHARE: f32 = 0.08;
pub const INSTALL_END: f32 = 0.97;

pub fn ratio(done: u64, total: u64) -> f32 {
    if total == 0 { 0.0 } else { (done as f64 / total as f64).clamp(0.0, 1.0) as f32 }
}

/// Общий ход 0..=1. `finished` — NSIS вышел с кодом 0 и результат проверен.
pub fn overall(unpack: f32, install: f32, finished: bool) -> f32 {
    if finished {
        return 1.0;
    }
    let u = unpack.clamp(0.0, 1.0);
    let i = install.clamp(0.0, 1.0);
    (u * UNPACK_SHARE + i * (INSTALL_END - UNPACK_SHARE)).min(INSTALL_END)
}

/// Доля работы NSIS 0..=1. Признаки только настоящие: сколько NSIS уже прочитал (`read`, счётчик ввода процесса;
/// `None`, если недоступен), рост папки установки (`growth`, новая установка) и доля файлов, изменённых после
/// запуска (`touched`, обновление на месте: рост почти нулевой).
///
/// По трассе настоящей установки (файл NSIS 349 МБ): в первые 3 с NSIS проверяет сумму собственного файла и читает
/// его целиком (счётчик сразу равен длине файла, это не ход), затем чтение идёт ровно до 2,57 длины файла, и
/// в последней трети времени одновременно растёт папка. Поэтому ход по чтению считается после первой длины файла.
pub const READ_CAP: f32 = 0.97;
pub const READ_TOTAL: f64 = 2.57;

pub fn install_ratio(read: Option<u64>, nsis_len: u64, growth: f32, touched: f32) -> f32 {
    let n = nsis_len as f64;
    let r = read.map_or(0.0, |b| ((b as f64 - n) / (READ_TOTAL * n - n)).clamp(0.0, 1.0) as f32) * READ_CAP;
    r.max(growth.clamp(0.0, 1.0)).max(touched.clamp(0.0, 1.0))
}

/// Вывод на экране догоняет настоящий ход плавно и никогда не обгоняет его и не идёт назад.
pub fn ease(shown: f32, target: f32, dt: f32) -> f32 {
    if target <= shown {
        return shown;
    }
    let k = 1.0 - (-dt * 6.0).exp();
    let step = ((target - shown) * k).max(0.0005 * dt * 60.0);
    (shown + step).min(target)
}

/// Оценка оставшегося времени: показывается только если ход устойчив.
#[derive(Default)]
pub struct Eta {
    s: VecDeque<(f64, f32)>,
}

impl Eta {
    pub fn push(&mut self, t: f64, p: f32) {
        if self.s.back().map_or(true, |&(lt, lp)| t > lt && p >= lp) {
            self.s.push_back((t, p));
        }
        while self.s.front().map_or(false, |&(ft, _)| t - ft > 60.0) {
            self.s.pop_front();
        }
    }

    /// Секунды до конца или `None`, пока оценка ненадёжна.
    pub fn estimate(&self) -> Option<u32> {
        let (&(t0, p0), &(t1, p1)) = (self.s.front()?, self.s.back()?);
        if t1 - t0 < 6.0 || p1 - p0 < 0.04 || p1 >= INSTALL_END {
            return None;
        }
        // скорость за всё окно и за последние 8 секунд должны совпадать
        let recent = self.s.iter().rev().find(|&&(t, _)| t1 - t >= 8.0).copied().unwrap_or((t0, p0));
        let rate_all = (p1 - p0) as f64 / (t1 - t0);
        let dt = t1 - recent.0;
        if dt < 3.0 {
            return None;
        }
        let rate_recent = (p1 - recent.1) as f64 / dt;
        if rate_all <= 0.0 || rate_recent <= 0.0 {
            return None;
        }
        let q = rate_recent / rate_all;
        if !(0.7..=1.4).contains(&q) {
            return None;
        }
        let left = (INSTALL_END - p1) as f64 / rate_recent;
        if !(2.0..=3600.0).contains(&left) {
            return None;
        }
        Some(left.round() as u32)
    }
}

/// Округление для показа: до 5 секунд, дальше до минуты.
pub fn eta_round(secs: u32) -> (u32, bool) {
    if secs < 60 { (((secs + 2) / 5).max(1) * 5, false) } else { ((secs + 30) / 60, true) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions() {
        assert_eq!(compare_versions("0.1.0", "0.1.0"), Ordering::Equal);
        assert_eq!(compare_versions("0.2.0", "0.1.9"), Ordering::Greater);
        assert_eq!(compare_versions("0.10.0", "0.9.0"), Ordering::Greater);
        assert_eq!(compare_versions("1.0", "1.0.0"), Ordering::Equal);
        assert_eq!(compare_versions("v1.2.3-beta", "1.2.4"), Ordering::Less);
        assert_eq!(compare_versions("", "0.0.1"), Ordering::Less);
    }

    #[test]
    fn path_text() {
        assert!(check_path_text(r"D:\Моя папка\Provenum").is_ok());
        assert_eq!(check_path_text(r"D:/Prog/Provenum/").unwrap(), PathBuf::from(r"D:\Prog\Provenum"));
        assert_eq!(check_path_text(""), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"relative\dir"), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"\\server\share\x"), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"D:\a?b"), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"D:\a\\b"), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"D:\a\b. "), Err(FolderProblem::Invalid));
        assert_eq!(check_path_text(r"D:\"), Err(FolderProblem::Unsuitable));
        assert_eq!(check_path_text(r"C:\Windows\Provenum"), Err(FolderProblem::Unsuitable));
        assert_eq!(check_path_text(&format!(r"D:\{}", "x".repeat(120))), Err(FolderProblem::TooLong));
    }

    #[test]
    fn pick() {
        assert_eq!(install_dir_from_pick(Path::new(r"D:\Programs"), "Provenum"), PathBuf::from(r"D:\Programs\Provenum"));
        assert_eq!(install_dir_from_pick(Path::new(r"D:\Programs\provenum"), "Provenum"), PathBuf::from(r"D:\Programs\provenum"));
    }

    #[test]
    fn space() {
        let (a, b) = space_needed(200 << 20, 70 << 20, false);
        assert!(a > 200 << 20 && b > 70 << 20);
        let (a, b) = space_needed(200 << 20, 70 << 20, true);
        assert!(a > 270 << 20 && b == 0);
    }

    #[test]
    fn probe() {
        let base = std::env::temp_dir().join(format!("pvn-plan-{}", std::process::id())).join("Моя папка");
        let dir = base.join("Provenum");
        let made = probe_folder(&dir).unwrap();
        assert_eq!(made.len(), 3);
        assert!(dir.is_dir());
        remove_created(&made);
        assert!(!dir.exists() && !base.exists());
        // файл вместо папки
        let f = std::env::temp_dir().join(format!("pvn-plan-file-{}", std::process::id()));
        std::fs::write(&f, b"x").unwrap();
        assert!(probe_folder(&f).is_err());
        assert!(probe_folder(&f.join("sub")).is_err());
        std::fs::remove_file(&f).unwrap();
    }

    #[test]
    fn progress_is_honest() {
        assert_eq!(overall(0.0, 0.0, false), 0.0);
        assert!((overall(1.0, 0.0, false) - UNPACK_SHARE).abs() < 1e-6);
        // всё скопировано, но NSIS ещё не вышел: не 100
        assert!(overall(1.0, 1.0, false) < 1.0);
        assert_eq!(overall(1.0, 1.0, true), 1.0);
        assert!(overall(1.0, 0.5, false) > overall(1.0, 0.4, false));
        assert!(overall(5.0, 7.0, false) <= INSTALL_END);
    }

    #[test]
    fn install_ratio_series() {
        let n = 1000u64;
        // новая установка: проверка суммы читает файл целиком, это ещё не ход
        assert_eq!(install_ratio(Some(1000), n, 0.0, 0.0), 0.0);
        assert!(install_ratio(Some(1785), n, 0.0, 0.0) > 0.45);
        assert!((install_ratio(Some(2570), n, 1.0, 0.0) - 1.0).abs() < 1e-6);
        // обновление: роста нет, ход идёт по чтению и по тронутым файлам
        assert!((install_ratio(Some(1785), n, 0.0, 0.0) - 0.485).abs() < 1e-3);
        assert!((install_ratio(Some(1400), n, 0.0, 0.7) - 0.7).abs() < 1e-6);
        // чтение целиком, записи ещё нет: выше READ_CAP не поднимаем
        assert!((install_ratio(Some(9000), n, 0.0, 0.0) - READ_CAP).abs() < 1e-6);
        // та же версия: сначала только чтение
        assert_eq!(install_ratio(Some(0), n, 0.0, 0.0), 0.0);
        // счётчик недоступен: работают рост и тронутые файлы
        assert!((install_ratio(None, n, 0.3, 0.0) - 0.3).abs() < 1e-6);
        assert!((install_ratio(None, n, 0.0, 0.5) - 0.5).abs() < 1e-6);
        assert_eq!(install_ratio(None, n, 0.0, 0.0), 0.0);
        assert_eq!(install_ratio(Some(99999), n, 3.0, 3.0), 1.0);
    }

    /// Настоящая трасса установки (секунда, прочитано байт, рост папки), NSIS 348 812 174 байта: ход без долгого
    /// стояния и без рывка в конце.
    #[test]
    fn real_trace_has_no_stall_and_no_jump() {
        let n = 348_812_174u64;
        let tr: [(f32, u64, f32); 17] = [
            (0.1, 0, 0.0), (3.2, 353_122_982, 0.0), (6.3, 378_436_262, 0.0), (9.5, 407_108_262, 0.0),
            (12.6, 436_828_838, 0.0), (15.7, 460_880_550, 0.0), (18.8, 491_338_406, 0.0), (22.0, 523_008_678, 0.0),
            (25.1, 557_759_142, 0.0), (28.2, 594_868_902, 0.0), (31.4, 624_425_638, 0.0), (34.8, 657_200_298, 0.0317),
            (38.7, 692_635_330, 0.1574), (42.9, 775_292_597, 0.4978), (47.0, 839_156_654, 0.7482),
            (50.8, 899_122_642, 0.9995), (51.3, 899_130_249, 0.9995),
        ];
        let mut prev = overall(1.0, 0.0, false);
        let mut prev_t = 0.0f32;
        for (t, read, g) in tr {
            let p = overall(1.0, install_ratio(Some(read), n, g, 0.0), false);
            assert!(p >= prev, "назад на {t}");
            // за секунду не больше 6 % и за любые 4 с не больше 25 %: рывка нет
            assert!(p - prev <= 0.07 * (t - prev_t).max(1.0), "рывок на {t}: {prev} -> {p}");
            if t > 6.0 && t < 45.0 {
                assert!(p - prev > 0.003, "стоит на {t}");
            }
            prev = p;
            prev_t = t;
        }
        assert!(prev > 0.95 && prev < 1.0, "в конце {prev}");
    }

    #[test]
    fn display_never_overtakes_or_goes_back() {
        let mut s = 0.0;
        for _ in 0..600 {
            let n = ease(s, 0.5, 1.0 / 60.0);
            assert!(n >= s && n <= 0.5);
            s = n;
        }
        assert!((s - 0.5).abs() < 1e-3);
        assert_eq!(ease(0.6, 0.5, 0.016), 0.6);
    }

    #[test]
    fn eta_needs_stable_progress() {
        let mut e = Eta::default();
        for i in 0..30 {
            e.push(i as f64, i as f32 * 0.01);
        }
        // постоянная скорость 1 %/с, сейчас 0,29: до 0,97 осталось 68 с
        let est = e.estimate().unwrap();
        assert!((60..=75).contains(&est), "{est}");
        // слишком рано
        let mut e = Eta::default();
        for i in 0..4 {
            e.push(i as f64, i as f32 * 0.02);
        }
        assert_eq!(e.estimate(), None);
        // скорость скачет: сначала быстро, потом стоим
        let mut e = Eta::default();
        for i in 0..10 {
            e.push(i as f64, i as f32 * 0.05);
        }
        for i in 10..22 {
            e.push(i as f64, 0.45 + (i - 10) as f32 * 0.001);
        }
        assert_eq!(e.estimate(), None);
    }

    #[test]
    fn eta_rounding() {
        assert_eq!(eta_round(3), (5, false));
        assert_eq!(eta_round(22), (20, false));
        assert_eq!(eta_round(59), (60, false));
        assert_eq!(eta_round(61), (1, true));
        assert_eq!(eta_round(200), (3, true));
    }
}

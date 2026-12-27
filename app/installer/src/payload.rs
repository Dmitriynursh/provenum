//! Содержимое, дописанное в конец exe: установщик NSIS, описание и концевик с длинами и хешами.
//!
//! Раскладка файла: `[оболочка][NSIS][описание][концевик]`.
//! Концевик (84 байта): длина NSIS (u64), длина описания (u32), SHA-256 NSIS, SHA-256 описания, метка `PVNMSET1`.
//! Все числа little-endian. Описание — строки `ключ=значение` в UTF-8.

use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::Path;

pub const MAGIC: &[u8; 8] = b"PVNMSET1";
pub const TRAILER: usize = 8 + 4 + 32 + 32 + 8;
const MAX_META: u32 = 64 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Meta {
    pub product: String,
    pub version: String,
    /// Имя главного exe в папке установки, например `provenum.exe`.
    pub exe: String,
    /// Ключ списка программ в HKCU, например `Software\Microsoft\Windows\CurrentVersion\Uninstall\Provenum`.
    pub uninst_key: String,
    /// Сколько байт займёт установка (известно при сборке).
    pub installed_bytes: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Payload {
    pub nsis_off: u64,
    pub nsis_len: u64,
    pub hash: [u8; 32],
    pub meta: Meta,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PayloadError {
    /// В конце файла нет метки: файл обрезан или это голая оболочка.
    NoPayload,
    /// Длины не сходятся с размером файла или описание не читается.
    Damaged,
    /// Хеш не сошёлся.
    HashMismatch,
    Io(String),
}

impl From<std::io::Error> for PayloadError {
    fn from(e: std::io::Error) -> Self {
        PayloadError::Io(e.to_string())
    }
}

pub fn parse_meta(text: &str) -> Option<Meta> {
    let mut m = Meta::default();
    let mut have = 0u8;
    for line in text.lines() {
        let Some((k, v)) = line.split_once('=') else { continue };
        match k.trim() {
            "product" => { m.product = v.to_string(); have |= 1 }
            "version" => { m.version = v.to_string(); have |= 2 }
            "exe" => { m.exe = v.to_string(); have |= 4 }
            "uninst_key" => { m.uninst_key = v.to_string(); have |= 8 }
            "installed_bytes" => { m.installed_bytes = v.trim().parse().ok()?; have |= 16 }
            _ => {}
        }
    }
    (have == 31 && !m.product.is_empty() && !m.exe.is_empty()).then_some(m)
}

#[cfg(test)]
pub fn render_meta(m: &Meta) -> String {
    format!(
        "product={}\nversion={}\nexe={}\nuninst_key={}\ninstalled_bytes={}\n",
        m.product, m.version, m.exe, m.uninst_key, m.installed_bytes
    )
}

/// Собрать концевик по готовым частям (для сборки и для тестов).
#[cfg(test)]
pub fn build_trailer(nsis_len: u64, meta: &[u8], h_nsis: [u8; 32]) -> Vec<u8> {
    let mut t = Vec::with_capacity(TRAILER);
    t.extend_from_slice(&nsis_len.to_le_bytes());
    t.extend_from_slice(&(meta.len() as u32).to_le_bytes());
    t.extend_from_slice(&h_nsis);
    t.extend_from_slice(&Sha256::digest(meta));
    t.extend_from_slice(MAGIC);
    t
}

/// Прочитать концевик и описание. Содержимое NSIS здесь не читается: его хеш проверяет [`extract`].
pub fn read<R: Read + Seek>(f: &mut R) -> Result<Payload, PayloadError> {
    let total = f.seek(SeekFrom::End(0))?;
    if total < TRAILER as u64 {
        return Err(PayloadError::NoPayload);
    }
    f.seek(SeekFrom::Start(total - TRAILER as u64))?;
    let mut t = [0u8; TRAILER];
    f.read_exact(&mut t)?;
    if &t[TRAILER - 8..] != MAGIC {
        return Err(PayloadError::NoPayload);
    }
    let nsis_len = u64::from_le_bytes(t[0..8].try_into().unwrap());
    let meta_len = u32::from_le_bytes(t[8..12].try_into().unwrap());
    let mut h_nsis = [0u8; 32];
    h_nsis.copy_from_slice(&t[12..44]);
    let h_meta = &t[44..76];
    let body = nsis_len.checked_add(meta_len as u64).and_then(|x| x.checked_add(TRAILER as u64));
    if meta_len == 0 || meta_len > MAX_META || nsis_len == 0 || body.map_or(true, |b| b > total) {
        return Err(PayloadError::Damaged);
    }
    let meta_off = total - TRAILER as u64 - meta_len as u64;
    f.seek(SeekFrom::Start(meta_off))?;
    let mut mb = vec![0u8; meta_len as usize];
    f.read_exact(&mut mb)?;
    if Sha256::digest(&mb).as_slice() != h_meta {
        return Err(PayloadError::Damaged);
    }
    let meta = std::str::from_utf8(&mb).ok().and_then(parse_meta).ok_or(PayloadError::Damaged)?;
    Ok(Payload { nsis_off: meta_off - nsis_len, nsis_len, hash: h_nsis, meta })
}

pub fn read_file(path: &Path) -> Result<Payload, PayloadError> {
    read(&mut File::open(path)?)
}

/// Только проверить хеш NSIS внутри файла, ничего не записывая и не запуская.
pub fn verify(src: &Path, p: &Payload) -> Result<(), PayloadError> {
    let mut f = File::open(src)?;
    f.seek(SeekFrom::Start(p.nsis_off))?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    let mut left = p.nsis_len;
    while left > 0 {
        let want = buf.len().min(left as usize);
        f.read_exact(&mut buf[..want]).map_err(|_| PayloadError::Damaged)?;
        h.update(&buf[..want]);
        left -= want as u64;
    }
    if h.finalize().as_slice() == p.hash { Ok(()) } else { Err(PayloadError::HashMismatch) }
}

/// Скопировать NSIS из файла в `dest` и проверить хеш за один проход. `step(сделано, всего)` возвращает `false` для отмены.
/// При любой неудаче `dest` удаляется: не проверенный установщик не остаётся на диске.
pub fn extract(src: &Path, p: &Payload, dest: &Path, mut step: impl FnMut(u64, u64) -> bool) -> Result<bool, PayloadError> {
    let r = (|| {
        let mut f = File::open(src)?;
        f.seek(SeekFrom::Start(p.nsis_off))?;
        let mut out = File::create_new(dest)?;
        let mut h = Sha256::new();
        let mut buf = vec![0u8; 1 << 20];
        let mut done = 0u64;
        while done < p.nsis_len {
            let want = buf.len().min((p.nsis_len - done) as usize);
            f.read_exact(&mut buf[..want]).map_err(|_| PayloadError::Damaged)?;
            h.update(&buf[..want]);
            out.write_all(&buf[..want])?;
            done += want as u64;
            if !step(done, p.nsis_len) {
                return Ok(false);
            }
        }
        out.flush()?;
        drop(out);
        if h.finalize().as_slice() != p.hash {
            return Err(PayloadError::HashMismatch);
        }
        Ok(true)
    })();
    if !matches!(r, Ok(true)) {
        let _ = std::fs::remove_file(dest);
    }
    r
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn meta() -> Meta {
        Meta { product: "Provenum".into(), version: "0.1.0".into(), exe: "provenum.exe".into(), uninst_key: "Software\\X\\Provenum".into(), installed_bytes: 123456 }
    }

    fn make(shell: &[u8], nsis: &[u8]) -> Vec<u8> {
        let mb = render_meta(&meta()).into_bytes();
        let mut v = shell.to_vec();
        v.extend_from_slice(nsis);
        v.extend_from_slice(&mb);
        v.extend(build_trailer(nsis.len() as u64, &mb, Sha256::digest(nsis).into()));
        v
    }

    #[test]
    fn roundtrip() {
        let v = make(b"MZshell", &[7u8; 5000]);
        let p = read(&mut Cursor::new(&v)).unwrap();
        assert_eq!(p.meta, meta());
        assert_eq!((p.nsis_off, p.nsis_len), (7, 5000));
    }

    #[test]
    fn bare_shell_has_no_payload() {
        assert_eq!(read(&mut Cursor::new(vec![0u8; 4000])), Err(PayloadError::NoPayload));
        assert_eq!(read(&mut Cursor::new(vec![0u8; 10])), Err(PayloadError::NoPayload));
    }

    #[test]
    fn truncated_file_is_damaged_or_missing() {
        let v = make(b"MZ", &[1u8; 3000]);
        let cut = &v[..v.len() - 5];
        assert_eq!(read(&mut Cursor::new(cut)), Err(PayloadError::NoPayload));
    }

    #[test]
    fn wrong_lengths_are_damaged() {
        let mut v = make(b"MZ", &[1u8; 100]);
        let n = v.len();
        v[n - TRAILER..n - TRAILER + 8].copy_from_slice(&u64::MAX.to_le_bytes());
        assert_eq!(read(&mut Cursor::new(&v)), Err(PayloadError::Damaged));
        let mut v = make(b"MZ", &[1u8; 100]);
        v[n - TRAILER..n - TRAILER + 8].copy_from_slice(&1_000_000u64.to_le_bytes());
        assert_eq!(read(&mut Cursor::new(&v)), Err(PayloadError::Damaged));
    }

    #[test]
    fn meta_is_checked_by_hash() {
        let mut v = make(b"MZ", &[1u8; 100]);
        let i = v.len() - TRAILER - 3;
        v[i] ^= 1;
        assert_eq!(read(&mut Cursor::new(&v)), Err(PayloadError::Damaged));
    }

    #[test]
    fn meta_requires_all_keys() {
        assert!(parse_meta("product=A\nversion=1\n").is_none());
        assert_eq!(parse_meta(&render_meta(&meta())), Some(meta()));
    }

    #[test]
    fn extract_checks_hash_and_cleans_up() {
        let dir = std::env::temp_dir().join(format!("pvn-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let nsis = vec![42u8; (3 << 20) + 17];
        let mut v = make(b"MZ shell", &nsis);
        let src = dir.join("a.exe");
        std::fs::write(&src, &v).unwrap();
        let p = read_file(&src).unwrap();
        let dest = dir.join("out.exe");
        let mut calls = 0;
        assert_eq!(extract(&src, &p, &dest, |d, t| { calls += 1; assert!(d <= t); true }), Ok(true));
        assert_eq!(std::fs::read(&dest).unwrap(), nsis);
        assert!(calls >= 4);
        std::fs::remove_file(&dest).unwrap();
        // отмена посреди копирования
        assert_eq!(extract(&src, &p, &dest, |_, _| false), Ok(false));
        assert!(!dest.exists());
        assert_eq!(verify(&src, &p), Ok(()));
        // порча одного байта внутри NSIS
        v[8 + 1000] ^= 0xff;
        std::fs::write(&src, &v).unwrap();
        let p = read_file(&src).unwrap();
        assert_eq!(verify(&src, &p), Err(PayloadError::HashMismatch));
        assert_eq!(extract(&src, &p, &dest, |_, _| true), Err(PayloadError::HashMismatch));
        assert!(!dest.exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}

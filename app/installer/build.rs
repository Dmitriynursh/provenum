// Ресурсы exe: значок, свойства (название, версия) и манифест с масштабом по монитору. Компилятор ресурсов из LLVM-MinGW.
// Название и версия берутся из PROVENUM_PRODUCT и PROVENUM_VERSION (их задаёт scripts/pack/build_app.py).
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=installer.manifest");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=PROVENUM_PRODUCT");
    println!("cargo:rerun-if-env-changed=PROVENUM_VERSION");
    println!("cargo:rerun-if-env-changed=PROVENUM_ICON");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let product = std::env::var("PROVENUM_PRODUCT").unwrap_or_else(|_| "Provenum".into());
    let version = std::env::var("PROVENUM_VERSION").unwrap_or_else(|_| env!("CARGO_PKG_VERSION").into());
    let icon = std::env::var("PROVENUM_ICON").unwrap_or_else(|_| "../src-tauri/icons/icon.ico".into());
    let icon = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join(icon);
    println!("cargo:rerun-if-changed={}", icon.display());
    let mut nums: Vec<u32> = version.split(['.', '-']).take(4).map(|p| p.parse().unwrap_or(0)).collect();
    nums.resize(4, 0);
    let v = format!("{},{},{},{}", nums[0], nums[1], nums[2], nums[3]);
    let vs = format!("{}.{}.{}.{}", nums[0], nums[1], nums[2], nums[3]);
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());
    let q = |s: &str| s.replace('\\', "\\\\").replace('"', "\\\"");
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("installer.manifest");
    let rc = format!(
        "#pragma code_page(65001)\n1 ICON \"{icon}\"\n1 24 \"{manifest}\"\n1 VERSIONINFO\nFILEVERSION {v}\nPRODUCTVERSION {v}\nFILEOS 0x40004\nFILETYPE 1\nBEGIN\n BLOCK \"StringFileInfo\"\n BEGIN\n  BLOCK \"040904B0\"\n  BEGIN\n   VALUE \"FileDescription\", \"{product} Setup\"\n   VALUE \"ProductName\", \"{product}\"\n   VALUE \"ProductVersion\", \"{vs}\"\n   VALUE \"FileVersion\", \"{vs}\"\n   VALUE \"InternalName\", \"provenum-setup\"\n   VALUE \"OriginalFilename\", \"provenum-setup.exe\"\n  END\n END\n BLOCK \"VarFileInfo\"\n BEGIN\n  VALUE \"Translation\", 0x409, 1200\n END\nEND\n",
        icon = q(&icon.to_string_lossy()),
        manifest = q(&manifest.to_string_lossy()),
        product = q(&product),
    );
    let rc_path = out.join("setup.rc");
    std::fs::write(&rc_path, rc).unwrap();
    let obj = out.join("setup_res.o");
    let mut done = false;
    for tool in ["x86_64-w64-mingw32-windres", "llvm-windres", "windres"] {
        if let Ok(st) = Command::new(tool).arg("--target=pe-x86-64").arg("-i").arg(&rc_path).arg("-o").arg(&obj).arg("-c").arg("65001").status() {
            if st.success() {
                done = true;
                break;
            }
        }
    }
    if !done {
        panic!("не удалось собрать ресурсы: нужен windres из LLVM-MinGW в PATH");
    }
    println!("cargo:rustc-link-arg-bins={}", obj.display());
}

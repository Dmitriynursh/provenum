//! Тексты на русском и английском. Язык берётся из языка Windows.

use crate::engine::{Fail, Stage};
use crate::plan::FolderProblem;

pub fn t(ru: bool, a: &str, b: &str) -> String {
    (if ru { a } else { b }).to_string()
}

pub fn size(ru: bool, bytes: u64) -> String {
    let mb = bytes as f64 / 1048576.0;
    if mb >= 1000.0 {
        let g = format!("{:.1}", mb / 1024.0);
        if ru { format!("{} ГБ", g.replace('.', ",")) } else { format!("{g} GB") }
    } else if ru {
        format!("{} МБ", mb.round() as u64)
    } else {
        format!("{} MB", mb.round() as u64)
    }
}

pub fn stage(ru: bool, s: Stage) -> String {
    match s {
        Stage::Check => t(ru, "Проверяю папку и место на диске", "Checking the folder and disk space"),
        Stage::Unpack => t(ru, "Проверяю и распаковываю файл установки", "Verifying and unpacking the installer"),
        Stage::Prepare => t(ru, "Готовлю папку установки", "Preparing the install folder"),
        Stage::App => t(ru, "Копирую программу", "Copying the program"),
        Stage::Core => t(ru, "Ставлю расчётное ядро", "Installing the calculation core"),
        Stage::Finish => t(ru, "Завершаю: ярлыки и запись в список программ", "Finishing: shortcuts and the programs list"),
    }
}

pub fn folder_problem(ru: bool, p: &FolderProblem) -> String {
    match p {
        FolderProblem::Invalid => t(ru, "Путь написан неверно. Нужна папка на диске, например D:\\Provenum.", "This path is not valid. Use a folder on a drive, for example D:\\Provenum."),
        FolderProblem::TooLong => t(ru, "Путь слишком длинный. Выберите папку ближе к корню диска.", "The path is too long. Choose a folder closer to the drive root."),
        FolderProblem::Unsuitable => t(ru, "Сюда ставить нельзя: это корень диска или системная папка.", "Not here: this is a drive root or a system folder."),
        FolderProblem::NoAccess => t(ru, "В эту папку нельзя записать. Выберите другую.", "This folder is not writable. Choose another one."),
    }
}

/// Заголовок и пояснение для экрана ошибки и для консоли.
pub fn fail_text(ru: bool, f: &Fail) -> (String, String) {
    match f {
        Fail::Corrupt => (
            t(ru, "Файл повреждён", "The file is damaged"),
            t(ru, "Установочный файл скачался не полностью или изменился. Скачайте его заново и запустите снова. Ничего не установлено.", "The installer was not downloaded completely or has changed. Download it again and run it again. Nothing was installed."),
        ),
        Fail::Running(_) => (
            t(ru, "Provenum открыт", "Provenum is open"),
            t(ru, "Закройте программу и повторите. Установщик сам её не закрывает: в ней могут быть несохранённые изменения.", "Close the program and try again. The installer never closes it by itself: it may hold unsaved changes."),
        ),
        Fail::NoSpace { need, have } => (
            t(ru, "Не хватает места", "Not enough disk space"),
            if ru {
                format!("Нужно {}, свободно {}. Освободите место или выберите другую папку.", size(true, *need), size(true, *have))
            } else {
                format!("Needs {}, {} free. Free some space or choose another folder.", size(false, *need), size(false, *have))
            },
        ),
        Fail::NoAccess => (
            t(ru, "Нет доступа к папке", "No access to the folder"),
            t(ru, "В эту папку нельзя записать. Выберите другую, например на диске D, или папку в своём профиле.", "This folder is not writable. Choose another one, for example on drive D or inside your profile."),
        ),
        Fail::BadFolder(p) => (t(ru, "Эту папку выбрать нельзя", "This folder cannot be used"), folder_problem(ru, p)),
        Fail::Downgrade(v) => (
            t(ru, "Уже стоит более новая версия", "A newer version is already installed"),
            if ru { format!("Установлена версия {v}, а этот файл старше. Скачайте свежий установочный файл.") } else { format!("Version {v} is installed and this file is older. Download a fresh installer.") },
        ),
        Fail::Nsis(c) => (
            t(ru, "Установка не завершилась", "Installation did not finish"),
            if ru {
                format!("Установщик остановился с ошибкой {c}. Закройте другие программы, которые могут держать файлы, и повторите. Уже установленная версия не удаляется.")
            } else {
                format!("The installer stopped with error {c}. Close other programs that may hold files and try again. An installed version is not removed.")
            },
        ),
        Fail::Incomplete => (
            t(ru, "Установка не завершилась", "Installation did not finish"),
            t(ru, "Установщик закончил работу, но программа в папке не найдена. Повторите установку.", "The installer finished but the program was not found in the folder. Try again."),
        ),
        Fail::Io(m) => (
            t(ru, "Не удалось подготовить установку", "Could not prepare the installation"),
            if ru { format!("{m}. Проверьте свободное место и повторите.") } else { format!("{m}. Check free disk space and try again.") },
        ),
        Fail::Cancelled => (t(ru, "Отменено", "Cancelled"), String::new()),
    }
}

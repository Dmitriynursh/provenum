"""Удаление секретов программы из хранилища Windows: `python -m analyst.service.forget` (без вопросов, из собранного ядра).

Удаляются только записи этой программы: служба «Provenum» и прежние имена служб (ключ модели и пароли баз первых версий). Имя службы
сверяется точно: записи `Provenum` и `имя@Provenum` — наши, а `NotProvenum`, `Provenum-другая` или `имя@Provenum2` — чужие и не трогаются. Папка проектов
человека и данные приложения здесь не затрагиваются никогда. Печатается только число удалённых записей; код 0, даже если удалять нечего.
"""

from __future__ import annotations

import os
import sys

from analyst.models.keys import LEGACY_SERVICE, SERVICE as MODEL_SERVICE

DB_PASSWORD_SERVICE = "analyst-desktop/source-password"  # то же имя, что в analyst.app (там тяжёлые импорты, здесь они не нужны)
SERVICES = (MODEL_SERVICE, LEGACY_SERVICE, DB_PASSWORD_SERVICE)
CRED_TYPE_GENERIC = 1


def services() -> tuple[str, ...]:
    """Имена наших служб. Подмена только для тестов (отдельная служба под своим именем), при флаге PROVENUM_FORGET_TEST=1."""
    override = os.environ.get("PROVENUM_FORGET_SERVICES")
    if override and os.environ.get("PROVENUM_FORGET_TEST") == "1":
        return tuple(x for x in override.split("|") if x)
    return SERVICES


def _targets(service: str) -> list[str]:
    """Имена записей хранилища нашей службы. keyring пишет первую запись службы под именем `служба`, остальные как `пользователь@служба`:
    совпадать должно имя службы целиком, а не часть имени."""
    import ctypes
    from ctypes import wintypes as wt

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR), ("Comment", wt.LPWSTR), ("LastWritten", FILETIME),
                    ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)), ("Persist", wt.DWORD),
                    ("AttributeCount", wt.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredEnumerateW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(CREDENTIAL)))]
    adv.CredEnumerateW.restype = wt.BOOL
    adv.CredFree.argtypes = [ctypes.c_void_p]
    out: list[str] = []
    for pattern in (service, f"*@{service}"):
        count = wt.DWORD(0)
        items = ctypes.POINTER(ctypes.POINTER(CREDENTIAL))()
        if not adv.CredEnumerateW(pattern, 0, ctypes.byref(count), ctypes.byref(items)):
            continue  # ничего не найдено или хранилище недоступно
        try:
            for i in range(count.value):
                cred = items[i].contents
                name = cred.TargetName or ""
                mine = name == service or (name.endswith("@" + service) and "@" not in name.rsplit("@", 1)[1])
                if cred.Type == CRED_TYPE_GENERIC and mine and name not in out:
                    out.append(name)
        finally:
            adv.CredFree(items)
    return out


def _delete(target: str) -> bool:
    import ctypes
    from ctypes import wintypes as wt

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    adv.CredDeleteW.restype = wt.BOOL
    return bool(adv.CredDeleteW(target, CRED_TYPE_GENERIC, 0))


def forget() -> int:
    """Удаляет записи наших служб, возвращает, сколько удалено. Не Windows — 0."""
    if os.name != "nt":
        return 0
    removed = 0
    for service in services():
        for target in _targets(service):
            if _delete(target):
                removed += 1
    return removed


def main() -> int:
    try:
        count = forget()
    except Exception:  # noqa: BLE001 - хранилище недоступно: сообщаем нулём и кодом, без подробностей и без секретов
        print(0)
        return 1
    print(count)
    return 0


if __name__ == "__main__":
    sys.exit(main())

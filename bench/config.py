"""Пути и подключение к учебному серверу.

Сервер один на всех исполнителей, его данные лежат в `.local/` ОСНОВНОЙ папки репозитория
(её находят через `git rev-parse --git-common-dir`). Пароли читаются из `.local/pg.json` и нигде не печатаются.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OPEN_SET = REPO / "bench" / "open"

# Три открытые базы: имя на сервере -> описание
DATABASES = {
    "bench_clear": "понятные имена",
    "bench_codes": "плохие имена и коды, без комментариев и внешних ключей",
    "bench_stock": "остатки, несколько валют, составные ключи",
}


def main_repo() -> Path:
    """Основная папка репозитория (не рабочая копия исполнителя)."""
    out = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return Path(out).parent


def shared_local() -> Path:
    """`.local/` основной папки: сервер, пароли, базы. Можно переопределить ANALYST_SHARED_LOCAL."""
    override = os.environ.get("ANALYST_SHARED_LOCAL")
    return Path(override) if override else main_repo() / ".local"


def own_local() -> Path:
    """`.local/` своей копии: результаты и журналы прогонов."""
    return REPO / ".local"


@dataclass(frozen=True, slots=True, repr=False)
class Account:
    user: str
    password: str

    def __repr__(self) -> str:  # пароль не попадает ни в журнал, ни в трассировку
        return f"Account(user={self.user!r}, password=***)"


@dataclass(frozen=True, slots=True)
class ServerInfo:
    host: str
    port: int
    admin: Account
    reader: Account
    writer: Account

    def dsn(self, role: str, database: str) -> str:
        acc: Account = getattr(self, role)
        return f"postgresql://{acc.user}:{acc.password}@{self.host}:{self.port}/{database}"


def load_server_info(path: Path | None = None) -> ServerInfo | None:
    """None, если сервер ещё не создан (нет `.local/pg.json`)."""
    path = path or shared_local() / "pg.json"
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return ServerInfo(
        host=raw["host"],
        port=int(raw["port"]),
        admin=Account(**raw["admin"]),
        reader=Account(**raw["reader"]),
        writer=Account(**raw["writer"]),
    )

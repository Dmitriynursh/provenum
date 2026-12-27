"""Ввод ключа модели владельцем: python -m analyst.models.set_key <имя подключения>.

Ключ спрашивается скрытым вводом и кладётся в хранилище Windows. На экран и в журнал не выводится.
"""

from __future__ import annotations

import getpass
import sys

from analyst.models.keys import SERVICE


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0].startswith("-"):
        print("Использование: python -m analyst.models.set_key <имя подключения>")
        return 2
    name = args[0]
    value = getpass.getpass(f"Ключ для «{name}» (ввод скрыт): ").strip()
    if not value:
        print("Пустой ключ не сохранён.")
        return 1
    import keyring

    keyring.set_password(SERVICE, name, value)
    print(f"Ключ «{name}» сохранён в хранилище Windows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

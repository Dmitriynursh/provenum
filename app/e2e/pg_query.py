"""Независимый расчёт для сквозных тестов: запрос к учебному серверу ролью reader, результат JSON в stdout.
Пароль берётся из переменной окружения E2E_PGPASSWORD и нигде не печатается."""
import asyncio
import json
import os
import sys
from decimal import Decimal

import asyncpg


async def main() -> None:
    con = await asyncpg.connect(host=os.environ["E2E_PGHOST"], port=int(os.environ["E2E_PGPORT"]), user=os.environ["E2E_PGUSER"],
                                password=os.environ["E2E_PGPASSWORD"], database=sys.argv[1])
    try:
        rows = await con.fetch(sys.argv[2], *sys.argv[3:])
    finally:
        await con.close()
    out = [[(str(v) if isinstance(v, Decimal) else v.isoformat() if hasattr(v, "isoformat") else v) for v in r.values()] for r in rows]
    print(json.dumps(out, ensure_ascii=False))


asyncio.run(main())

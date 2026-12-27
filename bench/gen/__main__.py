"""Создаёт три открытые базы на учебном сервере: `uv run python -m bench.gen [--rebuild] [--only имя]`.

Данные одинаковы при каждом запуске. Если база уже есть и её отпечаток (в комментарии к базе) совпадает,
она не трогается. Печатает число строк и время; пароли не печатает.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

import asyncpg

from bench.config import DATABASES, load_server_info
from bench.gen import clear, codes, stock
from bench.gen.common import Dataset

GENERATORS = {"bench_clear": clear.generate, "bench_codes": codes.generate, "bench_stock": stock.generate}


def stamp(ds: Dataset) -> str:
    return f"analyst-bench seed={ds.seed} digest={ds.digest()}"


async def build(ds: Dataset, rebuild: bool) -> str:
    info = load_server_info()
    if info is None:
        raise SystemExit("Нет .local/pg.json: сначала scripts\\pg.ps1 start")
    admin = await asyncpg.connect(info.dsn("admin", "postgres"))
    try:
        exists = await admin.fetchval("select 1 from pg_database where datname = $1", ds.database)
        if exists:
            current = await admin.fetchval(
                "select shobj_description(oid, 'pg_database') from pg_database where datname = $1", ds.database
            )
            if current == stamp(ds) and not rebuild:
                return "уже создана, отпечаток совпал"
            # чужие соединения не обрываем: ждём, пока база освободится (до 3 минут), иначе отказ
            for _ in range(90):
                busy = await admin.fetchval(
                    "select count(*) from pg_stat_activity where datname = $1 and pid <> pg_backend_pid()", ds.database)
                if not busy:
                    break
                await asyncio.sleep(2)
            else:
                raise SystemExit(f"{ds.database}: к базе подключены другие ({busy}); пересоздание отменено")
            await admin.execute(f'drop database "{ds.database}"')
        await admin.execute(f'create database "{ds.database}" template template0 encoding \'UTF8\'')
    finally:
        await admin.close()

    conn = await asyncpg.connect(info.dsn("admin", ds.database))
    try:
        async with conn.transaction():
            await conn.execute(ds.ddl)
            for t in ds.tables:
                await conn.copy_records_to_table(t.name, records=t.rows, columns=list(t.columns))
            for sql in ds.post_sql:
                await conn.execute(sql)
        await conn.execute("analyze")
    finally:
        await conn.close()
    admin = await asyncpg.connect(info.dsn("admin", "postgres"))
    try:
        await admin.execute(f'comment on database "{ds.database}" is \'{stamp(ds)}\'')
    finally:
        await admin.close()
    return "создана: " + ", ".join(f"{t.name}={len(t.rows)}" for t in ds.tables)


async def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="пересоздать, даже если отпечаток совпал")
    ap.add_argument("--only", choices=sorted(DATABASES))
    args = ap.parse_args(argv)
    for name, gen in GENERATORS.items():
        if args.only and args.only != name:
            continue
        t0 = time.time()
        ds = gen()
        msg = await build(ds, args.rebuild)
        print(f"{name}: {msg} ({time.time() - t0:.1f} с)")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))

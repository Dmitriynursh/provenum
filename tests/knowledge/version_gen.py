"""Генератор таблицы с исправлениями (версия +1 при тех же остальных полях ключа) для PostgreSQL и DuckDB (один SQL).

Форма: line_id (первичный, 1..N), person_id (около 90 из 1..100, с пропусками), month (первое число, 12 месяцев), kind (2 значения, второй не у всех),
amount (около 200 разных), version (smallint). Исправления: около доли ``share`` строк, версий до ``max_ver``; ``with_date`` — колонка даты записи."""

from __future__ import annotations


def version_sql(table: str = "acc", *, name: str = "version", share: float = 0.04, max_ver: int = 2, pk: bool = True, with_date: bool = False,
                vtype: str = "smallint") -> str:
    k = max(int(round(max_ver / 4 / max(share, 0.005))), 1)
    inner = (
        "select p, m, kk, v from "
        "(select i as p from generate_series(1, 100) g(i) where i % 10 <> 0) ps "
        "cross join generate_series(1, 12) ms(m) cross join generate_series(0, 1) ks(kk) "
        f"cross join generate_series(1, {max_ver}) vs(v) "
        f"where ((kk = 0 and (p * 13 + m * 7) % 10 < 7) or (kk = 1 and (p * 5 + m) % 4 = 0)) and (v = 1 or ((p * 17 + m * 29 + kk * 31) % {k} = 0 and v <= 1 + (p * 11 + m * 13 + kk) % 7 % {max_ver}))"
    )
    cols = (
        "p as person_id, make_date(2024, m, 1) as month, case when kk = 0 then 'plan' else 'fact' end as kind, "
        f"((p * 7 + m * 11 + v * 13 + kk) % 200 + 1)::numeric(12, 2) as amount, v::{vtype} as \"{name}\""
        + (", timestamp '2024-06-01 00:00:00' + (p * 100 + m * 10 + v)::int * interval '1 minute' as updated_at" if with_date else "")
    )
    body = f"select {cols} from ({inner}) q"
    if pk:
        return f"create table {table} as select row_number() over (order by person_id, month, kind, \"{name}\")::int as line_id, * from ({body}) z"
    return f"create table {table} as {body}"

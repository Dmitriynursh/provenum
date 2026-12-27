"""Регрессии замера: дерево в одной таблице, версии при длинном ключе, ложная связь к таблице событий. Оба источника: PostgreSQL и файлы."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analyst.contracts import FactKind
from analyst.knowledge import KnowledgeStore, learn_project

sys.path.insert(0, str(Path(__file__).parent))
from conftest import SCHEMA4  # noqa: E402
from test_learn_failure import FakeFiles  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture(params=["pg", "files"])
async def learned(request, tmp_path, executor4):
    proj = tmp_path / "p"
    if request.param == "pg":
        await learn_project(executor4, "s", proj)
    else:
        src = FakeFiles()
        src.con.execute("drop table orders")
        src.con.execute("drop table customers")
        for stmt in [x.strip() for x in SCHEMA4.split(";\n") if x.strip()]:
            src.con.execute(stmt)
        await learn_project(src, "local", proj)
    return KnowledgeStore(proj)


def facts(st, table, kind):
    return [f for f in st.facts() if f.table.endswith("." + table) and f.kind is kind]


async def test_tree_in_one_table_is_a_relation_to_itself(learned) -> None:
    rel = [f for f in facts(learned, "org_unit", FactKind.RELATION) if f.data["from"] == ["parent_unit_id"]]
    assert rel and rel[0].data["to"].endswith(".org_unit") and rel[0].data["to_columns"] == ["unit_id"]


async def test_row_versions_in_a_long_key(learned) -> None:
    keys = [f for f in facts(learned, "accrual", FactKind.KEY) if f.data.get("version")]
    assert keys and keys[0].data["version"] == "ver" and set(keys[0].data["entity"]) == {"emp", "month", "kind"}


async def test_no_versioned_relation_to_an_events_table_when_the_code_has_a_real_parent(learned) -> None:
    rel = facts(learned, "payroll", FactKind.RELATION)
    targets = {f.data["to"].rsplit(".", 1)[-1] for f in rel if f.data["from"] == ["emp_id"]}
    assert targets == {"staff"}, targets


async def test_employee_number_in_a_long_key_is_not_taken_for_the_version_counter(tmp_path) -> None:
    """В ключе (кто, месяц, вид, версия) номер сотрудника идёт первым и плотен внутри групп: счётчиком остаётся версия."""
    src = FakeFiles()
    src.con.execute("drop table orders")
    src.con.execute("drop table customers")
    src.con.execute(
        "create table acc as select e as emp, date '2024-01-01' + ((m - 1) * 31)::int as month, k as kind, v as ver, "
        "(e * 10 + m + v * 3)::numeric(12, 2) as amount, "
        "timestamp '2024-04-01 00:00:00' + (e * 10 + m + v * 3)::int * interval '1 minute' as updated_at "
        "from generate_series(1, 40) e(e) cross join generate_series(1, 3) m(m) cross join (values ('base'), ('bonus')) kk(k) "
        "cross join generate_series(1, 3) v(v) where v = 1 or (v = 2 and e <= 15) or (v = 3 and e <= 6)"
    )
    await learn_project(src, "local", tmp_path / "p")
    keys = [f for f in KnowledgeStore(tmp_path / "p").facts() if f.kind is FactKind.KEY and f.data.get("version")]
    assert keys and keys[0].data["version"] == "ver" and set(keys[0].data["entity"]) == {"emp", "month", "kind"}

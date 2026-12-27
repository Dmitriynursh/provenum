"""Изучение таблиц из файлов (DuckDB, изолированный процесс): те же решения, что для PostgreSQL, всё — предположения по данным."""

from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from analyst.contracts import FactKind, FactStatus, KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.knowledge.local import learn_local
from analyst.local.demo import make_demo
from analyst.local.executor import LocalExecutor
from analyst.local.files import FileService

pytestmark = [pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows"), pytest.mark.anyio]


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def data_dir():
    d = Path(tempfile.gettempdir()) / "provenum_test_data"
    d.mkdir(exist_ok=True)
    return d


async def _import(fs: FileService, path: Path, **extra) -> None:
    answers = extra.pop("answers", {})
    insp = await fs.inspect(str(path), answers=answers, **extra)
    spec = {"path": str(path), "name": path.name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": answers}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    await fs.import_file(spec)


@pytest.fixture(scope="module")
def demo(data_dir, tmp_path_factory):
    root = tmp_path_factory.mktemp("local_demo")

    async def go():
        ex = LocalExecutor(root / "proj", data_dir, require_full=True)
        try:
            files = {p.stem: p for p in make_demo(root / "files")}
            fs = FileService(ex)
            await _import(fs, files["stations"])
            await _import(fs, files["rentals"])
            await _import(fs, files["repairs"], headerRow=2, answers={"header_rows": "2", "totals": "drop"})
            learned = await learn_local(ex, "local", root / "proj")
            return learned, ex.isolation.level
        finally:
            await ex.stop()

    learned, level = asyncio.run(go())
    return KnowledgeStore(root / "proj", KnowledgeMode.AUTO), learned, level


def facts(st, table, kind):
    return [f for f in st.facts(f"main.{table}") if f.kind is kind]


def test_tables_are_main_dot_name_and_nothing_is_declared(demo) -> None:
    st, learned, _ = demo
    assert {t.name for t in st.tables()} == {"main.rentals", "main.stations", "main.repairs"}
    assert not learned.report.get("skipped")
    assert all(not f.evidence or all(e.get("by") != "constraint" for e in f.evidence) for f in st.facts())  # объявленных ключей в файлах нет


def test_whole_row_duplicates_are_found_and_asked(demo) -> None:
    st, _, _ = demo
    (d,) = [f for f in facts(st, "rentals", FactKind.TABLE) if "duplicate_rows" in f.data]
    assert d.data["duplicate_rows"] == 90 and d.data["rows"] == 2490 and d.affects_numbers
    assert "90" in d.text and "2490" in d.text
    # среди различных строк однозначен rental_id: row_number() по нему или GROUP BY убирает повторы верно
    assert d.data["key_after_dedup"] == [["rental_id"]] and d.data["key_after_dedup_doubts"] == {} and d.data["key_after_dedup_status"] == "verified"
    q = [q for q in st.questions() if q.kind == "duplicate_rows"]
    assert q and set(q[0].option_ids) == {"dedupe", "keep", "other"}
    # rental_id повторяется из-за тех же дублей: ключом он не называется
    assert any(f.data.get("unique") is False for f in facts(st, "rentals", FactKind.KEY))
    assert not [f for f in facts(st, "rentals", FactKind.GRAIN)]


def test_relation_between_files_dates_units_and_cyrillic_columns(demo) -> None:
    st, _, _ = demo
    (rel,) = facts(st, "rentals", FactKind.RELATION)
    assert rel.data["from"] == ["station_code"] and rel.data["to"] == "main.stations"
    assert {d.data["column"]: d.data["role"] for d in facts(st, "rentals", FactKind.DATE)}["booked_on"] == "main"
    assert any("main_date" == q.kind for q in st.questions())
    assert {u.data["column"] for u in facts(st, "rentals", FactKind.UNIT)} == {"duration_min", "distance_km"}
    assert {f.data["column"] for f in facts(st, "repairs", FactKind.UNIT)} == {"Работы / Часы"}  # колонки с пробелами и кириллицей
    (code,) = facts(st, "repairs", FactKind.CODE)
    assert code.data["column"] == "Станция"


def test_queries_went_through_the_isolated_process(demo) -> None:
    assert demo[2] == "full"  # AppContainer и Job Object: мимо изолированного процесса запросы изучения не идут


def test_cyrillic_files_wide_key_and_relation_between_them(data_dir, tmp_path) -> None:
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir)
        try:
            n = 60
            pq.write_table(
                pa.table(
                    {
                        "Номер заказа": list(range(1, n + 1)),
                        "Клиент": [1 + i % 7 for i in range(n)],
                        "Дата заказа": [date(2024, 1, 1 + i % 28) for i in range(n)],
                        "Сумма": [round(10 + i * 1.37, 2) for i in range(n)],
                    }
                ),
                tmp_path / "o.parquet",
            )
            pq.write_table(pa.table({"Клиент": list(range(1, 8)), "Название": [f"К{i}" for i in range(1, 8)]}), tmp_path / "c.parquet")
            # склад: ключ из четырёх колонок (склад, ячейка, товар, дата), объявленных ключей в файле нет
            rows = [(w, c, it, date(2024, 1, d)) for w in (1, 2) for c in (1, 2, 3) for it in (1, 2, 3) for d in (1, 2, 3, 4, 5)]
            pq.write_table(
                pa.table(
                    {
                        "wh": [r[0] for r in rows], "cell": [r[1] for r in rows], "item": [r[2] for r in rows], "as_of": [r[3] for r in rows],
                        "qty": [float(i % 17) for i in range(len(rows))],
                    }
                ),
                tmp_path / "s.parquet",
            )
            await ex.add_table("zakazy", tmp_path / "o.parquet")
            await ex.add_table("klienty", tmp_path / "c.parquet")
            await ex.add_table("sklad", tmp_path / "s.parquet")
            await learn_local(ex, "local", tmp_path / "proj")
        finally:
            await ex.stop()

    asyncio.run(go())
    st = KnowledgeStore(tmp_path / "proj", KnowledgeMode.AUTO)
    (g,) = facts(st, "zakazy", FactKind.GRAIN)
    assert g.data["columns"] == ["Номер заказа"]
    rel = facts(st, "zakazy", FactKind.RELATION)
    assert rel and rel[0].data["from"] == ["Клиент"] and rel[0].data["to"] == "main.klienty"
    assert any(d.data["column"] == "Дата заказа" for d in facts(st, "zakazy", FactKind.DATE))
    (wide,) = facts(st, "sklad", FactKind.GRAIN)
    assert set(wide.data["columns"]) == {"wh", "cell", "item", "as_of"}  # ключ из четырёх колонок найден без объявления
    assert all(f.status is not FactStatus.CONFIRMED for f in st.facts())


def test_key_after_dedup_doubt_when_the_unique_column_looks_like_a_measure(data_dir, tmp_path) -> None:
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            dist = [1000 + 37 * i for i in range(40)]
            dist += dist[:5]  # пять строк повторяются целиком
            pq.write_table(pa.table({"dist_m": dist, "kind": [i % 3 for i in range(len(dist))][:40] + [i % 3 for i in range(5)]}), tmp_path / "t.parquet")
            await ex.add_table("trips", tmp_path / "t.parquet")
            await learn_local(ex, "local", tmp_path / "proj")
        finally:
            await ex.stop()

    asyncio.run(go())
    st = KnowledgeStore(tmp_path / "proj", KnowledgeMode.AUTO)
    (d,) = [f for f in facts(st, "trips", FactKind.TABLE) if "duplicate_rows" in f.data]
    assert d.data["duplicate_rows"] == 5 and d.data["key_after_dedup"] == [["dist_m"]]
    assert d.data["key_after_dedup_doubts"] == {"dist_m": "key_doubt_measure"} and d.data["key_after_dedup_status"] == "assumed"


def test_overlapping_exports_of_one_set_get_overlap_rows(data_dir, tmp_path) -> None:
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            def table(lo: int, hi: int):
                ids = list(range(lo, hi))
                return pa.table({"rec_id": ids, "day": [date(2024, 1, 1 + i % 28) for i in ids], "amount": [float(i) for i in ids], "kind": [i % 4 for i in ids]})

            pq.write_table(table(1, 101), tmp_path / "a.parquet")
            pq.write_table(table(61, 161), tmp_path / "b.parquet")  # 40 строк (61..100) есть в обеих целиком
            await ex.add_table("export_a", tmp_path / "a.parquet")
            await ex.add_table("export_b", tmp_path / "b.parquet")
            await learn_local(ex, "local", tmp_path / "proj")
        finally:
            await ex.stop()

    asyncio.run(go())
    st = KnowledgeStore(tmp_path / "proj", KnowledgeMode.AUTO)
    for me, other in (("export_a", "export_b"), ("export_b", "export_a")):
        (s,) = [f for f in facts(st, me, FactKind.TABLE) if f.data.get("sibling", "").endswith(other)]
        assert s.data["overlap_rows"] == 40 and "40" in s.text
    q = [q for q in st.questions() if q.kind == "table_sibling"]
    assert q and set(q[0].option_ids) == {"distinct", "all", "no", "other"}

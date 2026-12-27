"""Сбой запроса или процесса расчётов не превращается в «ничего не нашлось»: изучение либо проходит полностью, либо честно частичное,
либо неудача, и тогда прежние знания не тронуты. Процесс падает или молчит на первом, пятом и последнем запросе."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from analyst.contracts import AnalystError, Column, ErrorCode, Limits, Query, Result
from analyst.knowledge import KnowledgeStore, learn_project
from analyst.knowledge.schema import ColumnSchema, TableSchema

pytestmark = pytest.mark.anyio


class FakeFiles:
    """Источник в памяти (DuckDB) с тем же интерфейсом, что у местного. ``fail_at`` — номера запросов (с 1), на которых «процесс» падает
    (``mode='die'`` — retryable-ошибка, ``'silent'`` — молчит: пустой ответ), ``times`` — сколько раз подряд на каждом."""

    def __init__(self, fail_at: set[int] = frozenset(), mode: str = "die", times: int = 1, retryable: bool = True) -> None:
        self.con = duckdb.connect()
        self.con.execute("create table orders as select i::int as order_id, (i % 7)::int as customer_id, "
                         "date '2024-01-01' + (i % 90)::int as created, (i * 3.5)::double as amount from range(1, 301) r(i)")
        self.con.execute("create table customers as select i::int as customer_id, 'Клиент ' || i as name from range(0, 7) r(i)")
        self.fail_at, self.mode, self.times, self.retryable = set(fail_at), mode, times, retryable
        self.calls = 0
        self._left: dict[int, int] = {}
        self._rows: dict[str, list[dict[str, Any]]] = {}

    async def schema(self) -> dict[str, TableSchema]:
        out = {}
        for (name,) in self.con.execute("select table_name from information_schema.tables").fetchall():
            rows = self.con.execute(f'select count(*) from "{name}"').fetchone()[0]
            t = TableSchema(f"main.{name}", "r", "", rows)
            for i, (cn, ct) in enumerate(self.con.execute(f"select column_name, data_type from information_schema.columns where table_name='{name}' order by ordinal_position").fetchall(), 1):
                t.columns.append(ColumnSchema(cn, ct.lower(), True, "", i))
            out[t.name] = t
        return out

    async def run(self, query: Query, limits: Limits) -> Result:
        self.calls += 1
        if self.calls in self.fail_at and self._left.setdefault(self.calls, self.times) > 0:
            self._left[self.calls] -= 1
            if self.mode == "die":
                raise AnalystError(ErrorCode.INTERNAL, "Процесс расчётов завершился.", "Повторите запрос.", retryable=self.retryable)
            if self.mode == "timeout":  # молчит: не ответил за предел времени
                raise AnalystError(ErrorCode.TIMEOUT, "Расчёт не уложился во время и остановлен.", "Сузьте.", retryable=True)
            ref = f"r-{self.calls:04d}"
            self._rows[ref] = []  # молчит: пустой ответ вместо строки
            return Result(ref, query, (), 0, False, datetime.now(UTC), 0, "", Path("x"))
        cur = self.con.execute(query.sql.replace("{{", "{{"))
        names = [d[0] for d in cur.description]
        data = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
        ref = f"r-{self.calls:04d}"
        self._rows[ref] = data
        return Result(ref, query, tuple(Column(n, "text") for n in names), len(data), False, datetime.now(UTC), 0, "", Path("x"))

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        return self._rows[ref][offset : offset + limit]

    def release(self, ref: str) -> None:
        self._rows.pop(ref, None)


async def total_calls() -> int:
    ok = FakeFiles()
    await __import__("analyst.knowledge.discover", fromlist=["Discoverer"]).Discoverer(ok, "local", __import__("analyst.knowledge.discover", fromlist=["DiscoverConfig"]).DiscoverConfig(), None).learn()
    return ok.calls


async def facts_count(project: Path) -> int:
    return len(KnowledgeStore(project).facts())


async def test_one_time_crash_is_retried_and_the_result_is_complete(tmp_path) -> None:
    n = await total_calls()
    base = tmp_path / "base"
    await learn_project(FakeFiles(), "local", base)
    for k in (1, 5, n):
        proj = tmp_path / f"k{k}"
        res = await learn_project(FakeFiles({k}), "local", proj)
        assert res.status == "complete" and res.report["retried"] == 1 and not res.report["skipped"]
        assert await facts_count(proj) == await facts_count(base)


@pytest.mark.parametrize("mode", ["die", "timeout"])
async def test_persistent_crash_is_never_a_silent_empty_success(tmp_path, mode) -> None:
    n = await total_calls()
    base = tmp_path / "base"
    await learn_project(FakeFiles(), "local", base)
    full = await facts_count(base)
    for k in (1, 5, n):
        proj = tmp_path / f"{mode}{k}"
        res = await learn_project(FakeFiles({k, k + 1, k + 2}, mode=mode, times=1), "local", proj)  # все три попытки одного запроса
        assert res.status == "partial", (mode, k, res.status)
        assert res.report["skipped"], (mode, k)  # что не вышло и почему названо
        assert 0 < await facts_count(proj) <= full


async def test_empty_answer_to_the_profile_query_is_not_a_success(tmp_path) -> None:
    res = await learn_project(FakeFiles({1}, mode="empty"), "local", tmp_path / "p")
    assert res.status == "partial" and res.report["skipped"] and res.report["not_learned"]


async def test_non_retryable_error_is_partial_not_silent(tmp_path) -> None:
    res = await learn_project(FakeFiles({5}, mode="die", retryable=False), "local", tmp_path / "p")
    assert res.status == "partial" and res.report["skipped"][0]["code"] == "internal"


async def test_everything_failing_is_a_failure_and_old_knowledge_stays(tmp_path) -> None:
    proj = tmp_path / "p"
    await learn_project(FakeFiles(), "local", proj)
    before = {p.name: p.read_text(encoding="utf8") for p in (proj / "knowledge" / "auto").glob("*.json")}
    with pytest.raises(AnalystError) as e:
        await learn_project(FakeFiles(set(range(1, 400)), mode="die"), "local", proj)
    assert "Изучение не удалось" in e.value.message and "Прежние знания не тронуты" in e.value.message
    assert {p.name: p.read_text(encoding="utf8") for p in (proj / "knowledge" / "auto").glob("*.json")} == before
    with pytest.raises(AnalystError):
        await learn_project(FakeFiles(set(range(1, 400)), mode="timeout"), "local", tmp_path / "new")
    assert not (tmp_path / "new" / "knowledge" / "auto").exists()


async def test_table_that_failed_to_profile_keeps_its_previous_knowledge(tmp_path) -> None:
    proj = tmp_path / "p"
    await learn_project(FakeFiles(), "local", proj)
    old = (proj / "knowledge" / "auto" / "main.customers.json").read_text(encoding="utf8")
    # первый запрос профиля первой таблицы (customers идёт первой по имени): падает всякий раз
    res = await learn_project(FakeFiles({1, 2, 3}, mode="die"), "local", proj)
    assert res.status == "partial" and res.report["not_learned"]
    kept = json.loads((proj / "knowledge" / "auto" / f"{res.report['not_learned'][0]}.json").read_text(encoding="utf8"))
    assert kept["facts"] and (proj / "knowledge" / "auto" / "main.customers.json").read_text(encoding="utf8") in (old, (proj / "knowledge" / "auto" / "main.customers.json").read_text(encoding="utf8"))

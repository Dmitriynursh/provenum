"""ShapeClassifier на учебных базах bench_* со знаниями от `analyst.knowledge learn` (настоящие, не мои заглушки).

Нет сервера или баз — пропуск с причиной. Знания изучаются в начале модуля (1–2 с на базу).
"""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from analyst.checks import SqlShapeClassifier
from analyst.checks.evaluate import DEFAULT_CASES
from analyst.contracts import Author, KnowledgeMode, Query, Shape
from analyst.guard import SqlGuard
from analyst.knowledge.learn import learn_project, open_knowledge
from analyst.sources import PostgresConfig, PostgresExecutor

pytestmark = pytest.mark.anyio

CASES = json.loads((DEFAULT_CASES / "shape_bench.json").read_text(encoding="utf-8"))["cases"]
DATABASES = sorted({c["db"] for c in CASES})


@pytest.fixture(scope="module")
async def bench(pg, tmp_path_factory):
    out = {}
    for db in DATABASES:
        r = pg["reader"]
        cfg = PostgresConfig(pg["host"], pg["port"], db, r["user"], r["password"], ssl="disable")
        project = tmp_path_factory.mktemp(f"proj_{db}")
        ex = PostgresExecutor(cfg, "s", project / "results", SqlGuard())
        try:
            await learn_project(ex, "s", project)
        except Exception as exc:  # база не создана на этом сервере
            pytest.skip(f"{db}: {type(exc).__name__}")
        out[db] = (ex, open_knowledge(project, "auto"))
    return out


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_bench_case(case, bench) -> None:
    ex, knowledge = bench[case["db"]]
    query = Query(case["sql"], "s", Author.AGENT)
    verdict = await SqlShapeClassifier().explain(query, knowledge, ex)
    print(f"{case['id']}: ждали {case['expect']}, {verdict.shape.value}: {verdict.reason}")
    assert verdict.shape.value == case["expect"], f"{case['why']} | {verdict.reason}"
    assert "не посчитан" not in verdict.reason


def test_model_reason_does_not_leak_knowledge() -> None:
    from analyst.checks.shape import ShapeVerdict

    for kind in ("form", "size", "check", "parse"):
        text = ShapeVerdict(Shape.ROWS, "полный текст: таблица staff, колонка id, значение 17", kind).model_reason
        assert "staff" not in text and "17" not in text and "id" not in text.split()

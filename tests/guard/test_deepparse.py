"""Свой разбор глубоких запросов: совпадает с обычным и не пропускает незнакомое молча."""

import postgast
import pytest

from analyst.contracts import Author, Query, Verdict
from analyst.guard import SqlGuard
from analyst.guard.deepparse import _decode, _parse_unbounded

SQLS = [
    "select 1.5e10, -7, true, null, 'я', x'ff', b'101', 99999999999999999999, $1::int, interval '1 day', array[1,2], row(1,2)",
    "select sum(a) filter (where b) over (partition by c order by d rows between 2 preceding and current row) from t",
    "with recursive r as (select 1 as n union all select n+1 from r) select * from r join s using (n) where r.n in (select 2)",
    "select * from t where a like 'x%' group by grouping sets ((a), (b)) having count(*) > 1 order by 1 desc nulls last limit 5",
]


@pytest.mark.parametrize("sql", SQLS)
def test_same_tree_as_postgast(sql):
    assert _parse_unbounded(sql) == postgast.parse(sql)


def test_unknown_field_is_an_error_not_a_blind_spot():
    msg = postgast.pg_query_pb2.ParseResult()
    with pytest.raises(ValueError, match="незнакомое поле"):
        _decode(msg, memoryview(bytes([0xFA, 0x7F, 0x01, 0x00])))  # поле 2047, строка из одного байта


def test_truncated_answer_is_an_error():
    data = _parse_unbounded("select 1").SerializeToString()
    with pytest.raises((ValueError, IndexError)):
        _decode(postgast.pg_query_pb2.ParseResult(), memoryview(data[:-1]))


@pytest.mark.parametrize("n", [200, 3000])
def test_forbidden_function_at_the_end_of_a_long_chain_is_not_allowed(n):
    sql = " union all ".join(["select 'a'"] * n + ["select pg_read_file('x')"])
    assert SqlGuard().decide(Query(sql, "x", author=Author.AGENT)).verdict is Verdict.DENY

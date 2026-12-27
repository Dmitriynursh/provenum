from __future__ import annotations

from decimal import Decimal

import pyarrow.parquet as pq

from analyst.sources.parquet_io import ParquetSink, read_rows


def test_numeric_keeps_all_digits(tmp_path) -> None:
    vals = [
        Decimal("123456789012345678.123456"),
        Decimal("0.10"),
        Decimal("-1.5"),
        None,
        Decimal("1E+3"),
        Decimal("0.000000000001"),
    ]
    p = tmp_path / "r.parquet"
    sink = ParquetSink(p, ["n", "i"], ["numeric", "int4"])
    sink.write([(v, i) for i, v in enumerate(vals[:3])])
    sink.write([(v, i) for i, v in enumerate(vals[3:])])
    sink.close()
    t = pq.read_table(p)
    assert str(t.schema.field("n").type).startswith("decimal128")
    got = t.column("n").to_pylist()
    assert got == [None if v is None else v for v in vals]
    assert got[0] == Decimal("123456789012345678.123456")
    assert got[1].as_tuple() == Decimal("0.100000000000").as_tuple()  # общий масштаб колонки, значение прежнее
    assert not list(tmp_path.glob("*.tmp*"))


def test_numeric_too_wide_stays_text(tmp_path) -> None:
    big = Decimal("1" * 30 + "." + "2" * 20)  # 50 знаков не помещаются в decimal128
    p = tmp_path / "r.parquet"
    sink = ParquetSink(p, ["n"], ["numeric"])
    sink.write([(big,), (Decimal("1"),)])
    sink.close()
    t = pq.read_table(p)
    assert t.column("n").to_pylist()[0] == format(big, "f")


def test_numeric_nan_stays_text(tmp_path) -> None:
    p = tmp_path / "r.parquet"
    sink = ParquetSink(p, ["n"], ["numeric"])
    sink.write([(Decimal("NaN"),), (Decimal("1.5"),)])
    sink.close()
    assert pq.read_table(p).column("n").to_pylist() == ["NaN", "1.5"]


def test_empty_result(tmp_path) -> None:
    p = tmp_path / "r.parquet"
    sink = ParquetSink(p, ["n", "t"], ["numeric", "text"])
    sink.close()
    assert pq.read_table(p).num_rows == 0


def test_read_paging(tmp_path) -> None:
    p = tmp_path / "r.parquet"
    sink = ParquetSink(p, ["i"], ["int4"])
    for k in range(0, 10000, 2500):
        sink.write([(i,) for i in range(k, k + 2500)])
    sink.close()
    assert [r["i"] for r in read_rows(p, 4090, 10)] == list(range(4090, 4100))
    assert read_rows(p, 9995, 50) == [{"i": i} for i in range(9995, 10000)]
    assert read_rows(p, 20000, 5) == []


def test_arrays_and_text_fallback(tmp_path) -> None:
    import datetime as dt
    import uuid

    p = tmp_path / "r.parquet"
    u = uuid.uuid4()
    sink = ParquetSink(p, ["a", "u", "d", "ts"], ["int4[]", "uuid", "date", "timestamptz"])
    ts = dt.datetime(2024, 1, 1, 12, tzinfo=dt.UTC)
    sink.write([([1, None, 3], u, dt.date(2024, 1, 2), ts)])
    sink.close()
    row = read_rows(p, 0, 1)[0]
    assert row["a"] == [1, None, 3] and row["u"] == str(u) and row["d"] == dt.date(2024, 1, 2) and row["ts"] == ts

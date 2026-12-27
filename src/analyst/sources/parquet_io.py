"""Запись результата в Parquet потоком и чтение обратно.

``numeric`` из asyncpg приходит как ``Decimal``. Сначала он пишется строкой (без потери знаков, поток не держит
всё в памяти), затем один раз переписывается в ``decimal128(p, s)`` с точностью, найденной по данным. Если число
не умещается в 38 знаков или это NaN/Infinity, колонка остаётся строкой — молча округлять нельзя.
"""

from __future__ import annotations

from datetime import UTC as _UTC
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

_INT = {"int2": pa.int16(), "int4": pa.int32(), "int8": pa.int64(), "oid": pa.int64()}
_FLOAT = {"float4": pa.float32(), "float8": pa.float64()}
_TEXT = {"text", "varchar", "bpchar", "name", "char", "citext", "unknown"}
_MAX_P = 38


def arrow_type(pg_type: str) -> tuple[pa.DataType, str]:
    """Тип Arrow по имени типа PostgreSQL и вид преобразования значения: 'plain', 'numeric', 'str'."""
    if pg_type.endswith("[]"):
        inner, kind = arrow_type(pg_type[:-2])
        if kind == "numeric":
            return pa.list_(pa.string()), "numeric_list"
        return pa.list_(inner), "list_" + kind
    if pg_type in _INT:
        return _INT[pg_type], "plain"
    if pg_type in _FLOAT:
        return _FLOAT[pg_type], "plain"
    if pg_type == "bool":
        return pa.bool_(), "plain"
    if pg_type in _TEXT:
        return pa.string(), "plain"
    if pg_type == "date":
        return pa.date32(), "plain"
    if pg_type == "timestamp":
        return pa.timestamp("us"), "plain"
    if pg_type == "timestamptz":
        return pa.timestamp("us", tz="UTC"), "plain"
    if pg_type == "time":
        return pa.time64("us"), "plain"
    if pg_type == "bytea":
        return pa.binary(), "plain"
    if pg_type == "numeric":
        return pa.string(), "numeric"
    return pa.string(), "str"  # uuid, json, interval, money, inet… — текстом, ничего не теряется


def _convert(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind == "plain":
        return value
    if kind == "numeric":
        return _dec_str(value)
    if kind == "str":
        return str(value)
    if kind == "numeric_list":
        return [None if v is None else _dec_str(v) for v in value]
    if kind == "list_plain":
        return list(value)
    if kind == "list_str":
        return [None if v is None else str(v) for v in value]
    return value


def _dec_str(d: Decimal) -> str:
    exp = d.as_tuple().exponent
    if isinstance(exp, int) and -1000 < exp < 1000:
        return format(d, "f")
    return str(d)


class _NumericStats:
    """Сколько знаков нужно колонке numeric, чтобы ничего не потерять."""

    __slots__ = ("ints", "scale", "fits", "seen")

    def __init__(self) -> None:
        self.ints = 0
        self.scale = 0
        self.fits = True
        self.seen = False

    def add(self, d: Decimal) -> None:
        self.seen = True
        t = d.as_tuple()
        if not isinstance(t.exponent, int):  # NaN, Infinity
            self.fits = False
            return
        scale = max(0, -t.exponent)
        ints = max(0, len(t.digits) + t.exponent)
        self.scale = max(self.scale, scale)
        self.ints = max(self.ints, ints)
        if self.ints + self.scale > _MAX_P:
            self.fits = False

    @property
    def decimal_type(self) -> pa.DataType | None:
        if not self.fits:
            return None
        if not self.seen:
            return pa.decimal128(_MAX_P, 10)
        return pa.decimal128(max(1, self.ints + self.scale), self.scale)


class ParquetSink:
    """Принимает строки пачками, пишет файл, в конце даёт итоговый путь."""

    def __init__(self, path: Path, names: list[str], pg_types: list[str]) -> None:
        self.path = path
        self._tmp = path.with_suffix(".tmp")
        self._names = names
        self._kinds: list[str] = []
        types: list[pa.DataType] = []
        for t in pg_types:
            at, kind = arrow_type(t)
            types.append(at)
            self._kinds.append(kind)
        self._schema = pa.schema([pa.field(n, t) for n, t in zip(names, types, strict=True)])
        self._writer = pq.ParquetWriter(self._tmp, self._schema, compression="zstd")
        self._stats: dict[int, _NumericStats] = {
            i: _NumericStats() for i, k in enumerate(self._kinds) if k == "numeric"
        }
        self.rows = 0

    def write(self, records: list[Any]) -> None:
        if not records:
            return
        cols: list[pa.Array] = []
        for i, kind in enumerate(self._kinds):
            raw = [r[i] for r in records]
            if i in self._stats:
                st = self._stats[i]
                for v in raw:
                    if v is not None:
                        st.add(v)
            cols.append(pa.array([_convert(v, kind) for v in raw], type=self._schema.field(i).type))
        self._writer.write_table(pa.Table.from_arrays(cols, schema=self._schema))
        self.rows += len(records)

    def abort(self) -> None:
        try:
            self._writer.close()
        finally:
            self._tmp.unlink(missing_ok=True)

    def close(self) -> Path:
        self._writer.close()
        fit = {i: s.decimal_type for i, s in self._stats.items() if s.decimal_type is not None}
        if not fit:
            self._tmp.replace(self.path)
            return self.path
        fields = [
            pa.field(f.name, fit.get(i, f.type)) for i, f in enumerate(self._schema)
        ]
        final = pa.schema(fields)
        out = self.path.with_suffix(".tmp2")
        src = pq.ParquetFile(self._tmp)
        try:
            with pq.ParquetWriter(out, final, compression="zstd") as w:
                for batch in src.iter_batches(batch_size=50_000):
                    arrays = []
                    for i, arr in enumerate(batch.columns):
                        if i in fit:
                            arr = pc.cast(arr, fit[i])
                        arrays.append(arr)
                    w.write_table(pa.Table.from_arrays(arrays, schema=final))
            src.close()
            out.replace(self.path)
        finally:
            self._tmp.unlink(missing_ok=True)
            out.unlink(missing_ok=True)
        return self.path


def _to_rows(batch: pa.RecordBatch) -> list[dict[str, Any]]:
    """В Windows у pyarrow нет базы часовых поясов, поэтому значения с поясом (всегда UTC) собираем сами."""
    cols: list[list[Any]] = []
    for arr in batch.columns:
        if pa.types.is_timestamp(arr.type) and arr.type.tz is not None:
            naive = arr.cast(pa.timestamp(arr.type.unit))
            cols.append([None if v is None else v.replace(tzinfo=_UTC) for v in naive.to_pylist()])
        else:
            cols.append(arr.to_pylist())
    names = batch.schema.names
    return [dict(zip(names, vals, strict=True)) for vals in zip(*cols, strict=True)] if cols else []


def read_rows(path: Path, offset: int, limit: int) -> list[dict[str, Any]]:
    pf = pq.ParquetFile(path)
    out: list[dict[str, Any]] = []
    skipped = 0
    for batch in pf.iter_batches(batch_size=4096):
        n = batch.num_rows
        if skipped + n <= offset:
            skipped += n
            continue
        start = max(0, offset - skipped)
        skipped += n
        rows = _to_rows(batch.slice(start))
        out.extend(rows[: limit - len(out)])
        if len(out) >= limit:
            break
    pf.close()
    return out


__all__ = ["ParquetSink", "arrow_type", "read_rows"]

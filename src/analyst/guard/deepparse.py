"""Разбор запроса без предела глубины.

``postgast.parse`` разбирает protobuf-ответ ``libpg_query`` С-кодом, у которого предел вложенности около 100. Левая цепочка
(`UNION ALL` на 99 таблиц, 60 `JOIN` подряд, длинная сумма) вкладывается на столько же уровней и получала отказ «Exceeded
upb_DecodeOptions_MaxDepth» на обычном запросе. Здесь тот же ответ читается своим разборщиком проводного формата, а
сообщение собирается через обычный интерфейс protobuf, где предела нет. Глубину ограничивает уже сам PostgreSQL
(«stack depth limit exceeded») и предел размера запроса.
"""

from __future__ import annotations

import contextlib
import ctypes
import struct
import sys
from collections.abc import Iterator

import postgast
from postgast.errors import check_error
from postgast.native import lib
from postgast.options import ParseMode, parser_options
from postgast.pg_query_pb2 import ParseResult

_DEPTH_HINT = ("MaxDepth", "max depth", "Error parsing message")


@contextlib.contextmanager
def deep_recursion(limit: int = 30000) -> Iterator[None]:
    """Временно поднимает предел рекурсии Python: дерево из тысяч уровней обходится рекурсивно."""
    old = sys.getrecursionlimit()
    if limit > old:
        sys.setrecursionlimit(limit)
    try:
        yield
    finally:
        sys.setrecursionlimit(old)


def parse_sql(sql: str) -> ParseResult:
    """``postgast.parse``, а при отказе из-за глубины — свой разбор того же ответа."""
    try:
        return postgast.parse(sql)
    except Exception as e:  # noqa: BLE001
        text = str(e)
        if not any(h in text for h in _DEPTH_HINT) and type(e).__name__ != "DecodeError":
            raise
    return _parse_unbounded(sql)


def _parse_unbounded(sql: str) -> ParseResult:
    options = parser_options(ParseMode.DEFAULT, standard_conforming_strings=True, backslash_quote=True, escape_string_warning=True)
    raw = sql.encode("utf-8")
    result = lib.pg_query_parse_protobuf(raw) if options == 0 else lib.pg_query_parse_protobuf_opts(raw, options)
    try:
        check_error(result)
        buf = result.parse_tree
        data = ctypes.string_at(buf.data, buf.len)
    finally:
        lib.pg_query_free_protobuf_parse_result(result)
    msg = ParseResult()
    with deep_recursion():
        _decode(msg, memoryview(data))
    return msg


def _varint(data: memoryview, pos: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def _signed(v: int, bits: int) -> int:
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >= 1 << (bits - 1) else v


def _decode(msg, data: memoryview) -> None:
    from google.protobuf.descriptor import FieldDescriptor as F

    fields = msg.DESCRIPTOR.fields_by_number
    pos, n = 0, len(data)
    while pos < n:
        key, pos = _varint(data, pos)
        num, wt = key >> 3, key & 7
        if wt == 0:
            value, pos = _varint(data, pos)
        elif wt == 1:
            value, pos = bytes(data[pos : pos + 8]), pos + 8
        elif wt == 5:
            value, pos = bytes(data[pos : pos + 4]), pos + 4
        elif wt == 2:
            ln, pos = _varint(data, pos)
            value, pos = data[pos : pos + ln], pos + ln
            if pos > n:
                raise ValueError("ответ разборщика оборван")
        else:
            raise ValueError(f"неизвестный тип поля {wt}")
        fd = fields.get(num)
        if fd is None:
            # Пропустить нельзя: защита не увидела бы часть запроса. Исключение превращается в отказ.
            raise ValueError(f"незнакомое поле {num} в {msg.DESCRIPTOR.name}")
        repeated = fd.is_repeated
        t = fd.type
        if t == F.TYPE_MESSAGE:
            sub = getattr(msg, fd.name).add() if repeated else getattr(msg, fd.name)
            if not repeated:
                sub.SetInParent()
            _decode(sub, value)
            continue
        if wt == 2 and t not in (F.TYPE_STRING, F.TYPE_BYTES):  # упакованный повторяющийся числовой
            items = []
            p = 0
            while p < len(value):
                v, p = _varint(value, p) if t in _VARINT else (None, p)
                items.append(_scalar(t, v))
            getattr(msg, fd.name).extend(items)
            continue
        val = bytes(value) if wt == 2 else value
        out = _scalar(t, val)
        if repeated:
            getattr(msg, fd.name).append(out)
        else:
            setattr(msg, fd.name, out)


_VARINT = {5, 3, 4, 8, 13, 14, 17, 18}  # int32, int64, uint64, bool, uint32, enum, sint32, sint64 (значения FieldDescriptor.TYPE_*)


def _scalar(t: int, v):
    from google.protobuf.descriptor import FieldDescriptor as F

    if t == F.TYPE_STRING:
        return v.decode("utf-8")
    if t == F.TYPE_BYTES:
        return bytes(v)
    if t == F.TYPE_BOOL:
        return bool(v)
    if t in (F.TYPE_INT32, F.TYPE_ENUM):
        return _signed(v, 32)
    if t == F.TYPE_INT64:
        return _signed(v, 64)
    if t in (F.TYPE_UINT32, F.TYPE_UINT64):
        return v
    if t == F.TYPE_SINT32 or t == F.TYPE_SINT64:
        return (v >> 1) ^ -(v & 1)
    if t == F.TYPE_DOUBLE:
        return struct.unpack("<d", v)[0]
    if t == F.TYPE_FLOAT:
        return struct.unpack("<f", v)[0]
    if t == F.TYPE_FIXED32:
        return struct.unpack("<I", v)[0]
    if t == F.TYPE_FIXED64:
        return struct.unpack("<Q", v)[0]
    if t == F.TYPE_SFIXED32:
        return struct.unpack("<i", v)[0]
    if t == F.TYPE_SFIXED64:
        return struct.unpack("<q", v)[0]
    raise ValueError(f"тип поля {t} не поддержан")

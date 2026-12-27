"""Схема базы из каталога: таблицы, колонки, объявленные ключи и внешние ключи."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from analyst.contracts import Limits, Result
from analyst.knowledge.model import fingerprint


class CatalogProbe(Protocol):
    async def run_catalog(self, name: str, limits: Limits = ...) -> Result: ...

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]: ...


@dataclass(slots=True)
class ColumnSchema:
    name: str
    type: str
    nullable: bool
    comment: str
    ordinal: int
    family: str = ""
    readable: bool = True  # False — роль не может читать эту колонку (право выдано на часть колонок)

    def __post_init__(self) -> None:
        self.family = family(self.type)

    @property
    def scale(self) -> int | None:
        m = re.search(r"\(\s*\d+\s*,\s*(\d+)\s*\)", self.type)
        return int(m.group(1)) if m else (0 if self.family == "int" else None)


@dataclass(slots=True)
class TableSchema:
    name: str  # схема.таблица
    kind: str  # r, p, v, m
    comment: str
    rows_estimate: int | None
    columns: list[ColumnSchema] = field(default_factory=list)
    primary: list[str] = field(default_factory=list)
    uniques: list[list[str]] = field(default_factory=list)
    foreign: list[tuple[list[str], str, list[str], str]] = field(default_factory=list)  # (колонки, таблица, колонки, имя)
    readable: bool = True  # False — у роли нет права читать таблицу: данные не изучаются и не запрашиваются
    fp_all: str = ""  # отпечаток полного набора колонок, если columns урезан до читаемых

    @property
    def fingerprint(self) -> str:
        return self.fp_all or fingerprint([(c.name, c.type) for c in self.columns])

    def readable_part(self) -> TableSchema:
        """Таблица только с колонками, которые роль может читать; отпечаток прежний, чтобы выдача права не считалась сменой схемы."""
        if all(c.readable for c in self.columns):
            return self
        keep = [c for c in self.columns if c.readable]
        return TableSchema(self.name, self.kind, self.comment, self.rows_estimate, keep, [x for x in self.primary if x in {c.name for c in keep}],
                           [u for u in self.uniques if set(u) <= {c.name for c in keep}],
                           [f for f in self.foreign if set(f[0]) <= {c.name for c in keep}], self.readable, self.fingerprint)

    def col(self, name: str) -> ColumnSchema:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)


def family(t: str) -> str:
    t = t.lower().strip()
    if t in ("smallint", "integer", "bigint", "int", "tinyint", "hugeint", "ubigint", "uinteger", "usmallint", "utinyint", "int4", "int8"):
        return "int"
    if t.startswith(("numeric", "decimal")):
        m = re.search(r"\(\s*\d+\s*,\s*(\d+)\s*\)", t)
        if m and int(m.group(1)) == 0:
            return "int"
        if re.search(r"\(\s*\d+\s*\)", t):
            return "int"  # numeric(10) — целое
        return "num"
    if t in ("real", "double precision", "double", "float", "float4", "float8"):
        return "float"
    if t.startswith(("character", "text", '"char"', "citext", "name", "bpchar", "varchar", "string")):
        return "text"
    if t == "date":
        return "date"
    if t.startswith("timestamp"):
        return "ts"
    if t == "boolean":
        return "bool"
    if t == "uuid":
        return "uuid"
    if t in ("json", "jsonb"):
        return "json"
    if t == "bytea":
        return "bin"
    return "other"


async def read_schema(probe: CatalogProbe) -> dict[str, TableSchema]:
    res = await probe.run_catalog("columns")
    tables: dict[str, TableSchema] = {}
    rows = await probe.read(res.ref, 0, max(res.rows, 1))
    _release(probe, res.ref)
    for r in rows:
        name = f"{r['schema_name']}.{r['table_name']}"
        t = tables.get(name)
        if t is None:
            t = tables[name] = TableSchema(
                name, r["kind"], r["table_comment"] or "", r["rows_estimate"] if (r["rows_estimate"] or 0) >= 0 else None,
                readable=bool(r.get("can_read", True)),
            )
        t.columns.append(ColumnSchema(r["column_name"], r["column_type"], not r["not_null"], r["column_comment"] or "", r["ordinal"],
                                      readable=bool(r.get("can_read", True)) and bool(r.get("column_can_read", True))))
    res = await probe.run_catalog("constraints")
    rows = await probe.read(res.ref, 0, max(res.rows, 1))
    _release(probe, res.ref)
    for r in rows:
        t = tables.get(f"{r['schema_name']}.{r['table_name']}")
        if t is None or not r["columns"]:
            continue
        if r["kind"] == "p":
            t.primary = list(r["columns"])
        elif r["kind"] == "u":
            t.uniques.append(list(r["columns"]))
        elif r["kind"] == "f" and r["ref_table"]:
            t.foreign.append((list(r["columns"]), f"{r['ref_schema']}.{r['ref_table']}", list(r["ref_columns"] or ()), r["constraint_name"]))
    return tables


def _release(probe: object, ref: str) -> None:
    release = getattr(probe, "release", None)
    if release is not None:
        release(ref)

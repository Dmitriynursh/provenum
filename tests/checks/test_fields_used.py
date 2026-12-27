"""Проверки читают поля знаний только по именам из общего списка ядра (`analyst.knowledge.fields`): имя в кавычках, которого там нет,
ломает тест, а не проходит молча."""

from __future__ import annotations

import re
from pathlib import Path

from analyst.knowledge import fields as F

CHECKS = Path(__file__).resolve().parents[2] / "src" / "analyst" / "checks"
KNOWN = {v for v in vars(F).values() if isinstance(v, str)}
# значения полей, которых в общем списке нет: имена колонок знаний, которые пишут сами проверки для шагов, и служебные
OWN = {"table", "unresolved", "date_steps", "sql", "name", "unit", "factor", "columns", "role", "main", "data", "text"}


def test_every_field_name_read_from_fact_data_is_in_the_core_list() -> None:
    bad: list[str] = []
    for path in sorted(CHECKS.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for name in re.findall(r'\bdata\.get\("(\w+)"|\bdata\["(\w+)"\]', source):
            field = name[0] or name[1]
            if field not in KNOWN and field not in OWN:
                bad.append(f"{path.name}: {field}")
    assert not bad, bad


def test_fields_the_checks_read_exist_in_the_core_list() -> None:
    for name in ("DUPLICATE_ROWS", "KEY_AFTER_DEDUP", "KEY_AFTER_DEDUP_STATUS", "DUPLICATES_POLICY", "SIBLING", "COPY_OF", "OVERLAP_ROWS",
                 "UNION_POLICY", "CURRENCY_POLICY", "VERSION_CHOICE", "VERSIONED_BY", "DATE_COLUMN", "VERSION_PICK", "SQL_CONDITION",
                 "ALWAYS", "VALUES_CHANGED", "INTENDED", "DANGLING_POLICY", "DANGLING_ROWS", "UNIT_POLICY"):
        assert hasattr(F, name), name

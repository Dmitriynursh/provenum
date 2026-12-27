"""Слова для человека живут в каталоге `src/analyst/text`, а не в коде службы: в src/analyst/service нет русских строк (кроме комментариев и описаний модулей)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[2] / "src" / "analyst" / "service"
CYR = re.compile(r"[А-Яа-яЁё]")


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            b = n.body
            if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant) and isinstance(b[0].value.value, str):
                out.add(id(b[0].value))
    return out


def test_no_russian_string_literals_in_the_service():
    bad = []
    for path in sorted(SERVICE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstrings(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and CYR.search(n.value) and id(n) not in docs:
                bad.append(f"{path.name}:{n.lineno} {n.value[:50]!r}")
    assert not bad, "русские строки вне каталога:\n" + "\n".join(bad[:40])

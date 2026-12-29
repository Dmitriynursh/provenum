"""Дочерний процесс службы не должен наследовать её stdin: это канал протокола, чужой процесс прочитал бы запросы окна."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "analyst"
DIRS = ("service", "local", "sources", "agent", "mcp", "models")
CALLS = {"run", "Popen", "check_output", "check_call", "call", "create_subprocess_exec", "create_subprocess_shell"}


def _launches(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
        owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
        if (owner == "subprocess" and name in CALLS) or (owner == "asyncio" and name in ("create_subprocess_exec", "create_subprocess_shell")) \
                or (owner == "os" and name in ("system", "popen")):
            yield node, owner, name


def test_every_child_process_gets_its_own_stdin():
    bad = []
    for d in DIRS:
        for path in sorted((SRC / d).rglob("*.py")):
            for node, owner, name in _launches(ast.parse(path.read_text(encoding="utf-8"))):
                kws = {k.arg for k in node.keywords}
                if owner == "os" or ("stdin" not in kws and "input" not in kws):
                    bad.append(f"{path.relative_to(SRC.parent)}:{node.lineno} {owner}.{name}")
    assert not bad, "запуск без stdin=DEVNULL (или PIPE/input):\n" + "\n".join(bad)

"""YAML проекта: только `safe_load`, постоянный порядок полей, юникод как есть."""

from __future__ import annotations

from typing import Any

import yaml


_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # тот же безопасный разбор, но на libyaml: в 20 раз быстрее


def _plain_str(dumper: Any, value: str) -> Any:
    return dumper.represent_str(str(value))  # Msg и другие подклассы str пишутся простой строкой


yaml.SafeDumper.add_multi_representer(str, _plain_str)


def load(text: str) -> Any:
    return yaml.load(text, Loader=_LOADER)  # noqa: S506 - SafeLoader


def dump(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10_000)


def ordered(data: dict[str, Any], order: tuple[str, ...]) -> dict[str, Any]:
    """Известные поля в постоянном порядке, затем неизвестные как были (чужие поля не теряем)."""
    out = {k: data[k] for k in order if k in data}
    out.update({k: v for k, v in data.items() if k not in out})
    return out

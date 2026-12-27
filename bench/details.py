"""Подробности упавших проверок слепых и полуслепых наборов — в файл под `.local`, а не в вывод теста."""

from __future__ import annotations


def details(name: str, obj: object) -> str:
    """Подробности упавшей проверки уходят в файл под `.local`, в вывод теста попадают только числа и имя файла.

    У наборов spare, spare2, spare3 названия ловушек и номера вопросов в выводе тестов не появляются (они не слепые или должны остаться слепыми).
    """
    import json

    from bench.config import own_local

    path = own_local() / "bench" / "test-details"
    path.mkdir(parents=True, exist_ok=True)
    f = path / f"{name}.json"
    f.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return f"подробности в {f.relative_to(own_local().parent)}"

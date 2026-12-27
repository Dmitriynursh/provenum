"""`python -m analyst.service.forget`: только свои записи хранилища Windows, под отдельным именем службы; настоящие записи Provenum не читаются и не удаляются."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="хранилище Windows")
SRC = str(Path(__file__).resolve().parents[2] / "src")


def run_forget(own: str) -> tuple[int, str]:
    env = {**os.environ, "PYTHONPATH": SRC, "PROVENUM_FORGET_TEST": "1", "PROVENUM_FORGET_SERVICES": own}
    p = subprocess.run([sys.executable, "-m", "analyst.service.forget"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout.strip()


def test_only_exact_service_entries_are_removed_and_the_count_is_printed():
    import keyring

    tag = uuid.uuid4().hex[:10]
    own = f"ProvenumTest-{tag}"
    decoys = [f"{own}-other", f"Not{own}", f"{own}2"]  # в имени встречается наше, но служба другая
    made = [(own, "model:key"), (own, "pg:1:a"), *((d, "u") for d in decoys)]
    try:
        for service, user in made:
            keyring.set_password(service, user, "значение-для-теста")
        keyring.set_password(own, "pg:2:b", "значение-для-теста")  # третья запись службы пишется составным именем «пользователь@служба»
        made.append((own, "pg:2:b"))
        code, out = run_forget(own)
        assert code == 0 and out == "3"  # напечатано лишь число
        assert keyring.get_password(own, "model:key") is None and keyring.get_password(own, "pg:1:a") is None
        for d in decoys:
            assert keyring.get_password(d, "u") == "значение-для-теста"  # чужие записи остались
        code, out = run_forget(own)
        assert code == 0 and out == "0"  # удалять нечего — код 0
    finally:
        for service, user in made:
            try:
                keyring.delete_password(service, user)
            except Exception:  # noqa: BLE001
                pass


def test_real_service_names_are_the_ones_of_the_program():
    from analyst.service import forget

    assert "Provenum" in forget.SERVICES and "analyst-desktop/source-password" in forget.SERVICES and "analyst-desktop/model-key" in forget.SERVICES
    os.environ.pop("PROVENUM_FORGET_SERVICES", None)
    assert forget.services() == forget.SERVICES  # без флага теста подмена имён не действует

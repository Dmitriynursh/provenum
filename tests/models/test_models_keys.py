from __future__ import annotations

import sys
import types

import pytest

from analyst.models import ModelConfigError
from analyst.models.keys import SERVICE, get_key, redact
from analyst.models import set_key


class FakeKeyring(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("keyring")
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, name):
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self.store[(service, name)] = value


@pytest.fixture
def fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setitem(sys.modules, "keyring", fake)
    return fake


def test_set_key_asks_hidden_and_saves(fake_keyring, monkeypatch, capsys):
    monkeypatch.setattr(set_key.getpass, "getpass", lambda prompt: "  sk-test-VALUE-123456 ")
    assert set_key.main(["prod"]) == 0
    assert fake_keyring.store == {(SERVICE, "prod"): "sk-test-VALUE-123456"}
    out = capsys.readouterr().out
    assert "sk-test-VALUE" not in out
    assert get_key("prod").reveal() == "sk-test-VALUE-123456"


def test_set_key_usage_and_empty(fake_keyring, monkeypatch):
    assert set_key.main([]) == 2
    assert set_key.main(["a", "b"]) == 2
    monkeypatch.setattr(set_key.getpass, "getpass", lambda prompt: "   ")
    assert set_key.main(["a"]) == 1
    assert fake_keyring.store == {}


def test_missing_key_tells_what_to_do(fake_keyring):
    with pytest.raises(ModelConfigError, match="set_key prod"):
        get_key("prod")


def test_broken_keyring_does_not_leak(monkeypatch):
    class Broken(types.ModuleType):
        def get_password(self, *a):
            raise RuntimeError("секретный-текст")

    monkeypatch.setitem(sys.modules, "keyring", Broken("keyring"))
    with pytest.raises(ModelConfigError) as e:
        get_key("x")
    assert "секретный" not in e.value.message


def test_redact():
    assert redact("ключ sk-abcdef-123 тут", "sk-abcdef-123") == "ключ *** тут"
    assert redact("коротко ab", "ab") == "коротко ab"  # слишком короткое не трогаем

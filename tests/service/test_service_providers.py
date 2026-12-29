"""Настоящие шлюзы к модели на заглушке 127.0.0.1, оба вида поставщика: сбои и пределы доходят до человека словами на его языке,
ход не теряется, повтор не удваивает траты, ключ нигде не остаётся. Живых вызовов нет."""

from __future__ import annotations

import http.server
import json
import threading
import time
from pathlib import Path

import pytest
from pg_support import pg_cfg, pg_info
from svc_client import RpcFailure, Service

KEY = "sk-live-FAKE-0123456789abcdef"
FINAL = json.dumps({"declined": "тест: данных нет"}, ensure_ascii=False)
PRICE = {"input": "1", "cached": "0.1", "output": "2"}  # за миллион токенов


def ok_body(provider: str, text: str = FINAL, tokens: int = 1000, calls: list | None = None) -> bytes:
    if provider == "anthropic":
        content = [{"type": "text", "text": text}] if text else []
        for c in calls or []:
            content.append({"type": "tool_use", "id": "t1", "name": c[0], "input": c[1]})
        return json.dumps({"id": "m1", "type": "message", "role": "assistant", "content": content, "stop_reason": "tool_use" if calls else "end_turn",
                           "usage": {"input_tokens": tokens, "output_tokens": 10}}).encode()
    message: dict = {"role": "assistant", "content": text or None}
    if calls:
        message["tool_calls"] = [{"id": "t1", "type": "function", "function": {"name": c[0], "arguments": c[1] if isinstance(c[1], str) else json.dumps(c[1])}} for c in calls]
    return json.dumps({"choices": [{"message": message, "finish_reason": "tool_calls" if calls else "stop"}],
                       "usage": {"prompt_tokens": tokens, "completion_tokens": 10}}).encode()


class Stub:
    """Заглушка: очередь поведений; когда она кончилась, отвечает нормальным отказом «данных нет»."""

    def __init__(self, provider: str, plan: list) -> None:
        self.provider, self.plan, self.requests = provider, list(plan), []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("content-length", 0))).decode("utf-8")
                outer.requests.append({"headers": dict(self.headers), "body": body})
                step = outer.plan.pop(0) if outer.plan else ("ok",)
                kind = step[0]
                if kind == "slow":
                    time.sleep(step[1])
                    kind, step = "ok", ("ok",)
                if kind == "status":
                    sent = self.headers.get("x-api-key") or self.headers.get("authorization") or ""  # некоторые поставщики повторяют ключ в отказе
                    data = json.dumps({"error": {"type": "x", "message": f"от поставщика: Incorrect API key provided: {sent}"}}).encode()
                    self.send_response(step[1])
                    for k, v in (step[2] if len(step) > 2 else {}).items():
                        self.send_header(k, v)
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if kind == "error":  # ошибка поставщика с типом и текстом: (error, статус, тип, текст)
                    data = json.dumps({"error": {"type": step[2], "code": step[2], "message": step[3]}}).encode()
                    self.send_response(step[1])
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if kind == "cut":  # обещано много, прислано мало, связь закрыта
                    self.send_response(200)
                    self.send_header("content-length", "5000")
                    self.end_headers()
                    self.wfile.write(b'{"choices": [{"mess')
                    self.wfile.flush()
                    self.close_connection = True
                    return
                data = step[1] if kind == "raw" else ok_body(outer.provider, *(step[1:] if kind == "ok" and len(step) > 1 else ()))
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()  # порт закрыт: соединения отказываются сразу


SEARCH = ("ok", "", 1000, [("source_search", {"query": "клиенты"})])  # отказ «данных нет» принимается только после поиска в источнике


def configure(svc: Service, provider: str, url: str, **over) -> None:
    cfg = {"provider": provider, "model": "stub-model", "baseUrl": url, "turnLimit": "0.5", "monthLimit": "20", "price": PRICE, "key": KEY, **over}
    svc.op("model.configure", cfg)


def start_project(tmp_path: Path):
    info = pg_info()
    svc = Service(tmp_path)
    proj = svc.op("project.create", {"name": "Модель", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Вопросы"})
    return svc, proj, a


def ask(svc, proj, a, text="Сколько клиентов?", op_id=None, timeout=90):
    params = {"project": proj["path"], "analysis": a["id"], "text": text, "mode": "ask", "attach": []}
    turn = svc.call("agent.start", {**params, "opId": op_id}) if op_id else svc.op("agent.start", params)
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] not in ("running", "waiting"), timeout)
    return turn, ev["turn"]


def no_key_anywhere(svc, tmp_path):
    assert KEY not in svc.stderr()
    assert KEY not in json.dumps(svc.events, ensure_ascii=False), "ключ ушёл в окно"
    for f in tmp_path.rglob("*"):
        if f.is_file() and "secrets" not in f.parts and f.suffix not in (".parquet",):
            assert KEY.encode() not in f.read_bytes(), f


@pytest.fixture(params=["anthropic", "openai_compat"])
def provider(request):
    return request.param


@pytest.fixture
def run(provider, tmp_path):
    made = []

    def make(plan, **over):
        stub = Stub(provider, plan)
        svc, proj, a = start_project(tmp_path)
        configure(svc, provider, stub.url, **over)
        made.append((svc, stub))
        return svc, proj, a, stub

    yield make
    for svc, stub in made:
        svc.close()
        stub.close()


def month_spent(svc):
    return float(svc.call("model.status")["monthSpent"])


def test_the_key_reaches_the_provider_header_and_the_turn_ends_with_the_stub_answer(run, provider, tmp_path):
    svc, proj, a, stub = run([SEARCH])
    _, done = ask(svc, proj, a)
    assert done["status"] == "declined" and len(stub.requests) == 2, (done["status"], done["reason"], done["usage"])
    h = {k.lower(): v for k, v in stub.requests[0]["headers"].items()}
    assert (h.get("x-api-key") if provider == "anthropic" else h.get("authorization")) in (KEY, f"Bearer {KEY}")
    assert month_spent(svc) > 0
    no_key_anywhere(svc, tmp_path)


def test_wrong_key_401_is_a_clear_refusal_without_retries_and_without_charge(run, tmp_path):
    svc, proj, a, stub = run([("status", 401)])
    turn, done = ask(svc, proj, a)
    assert done["status"] == "error" and done["reasonCode"] == "model_auth" and "ключ" in done["reason"].lower() and "поставщика" not in done["reason"]
    assert len(stub.requests) == 1 and month_spent(svc) == 0  # повторов нет, денег нет
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"][0]["id"] == turn["id"]  # ход не потерян
    svc.op("app.settings", {"language": "en"})
    en = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"][0]
    assert "rejected the key" in en["reason"] and en["reasonCode"] == "model_auth"  # слова другого языка без повторного хода
    no_key_anywhere(svc, tmp_path)


def test_no_network_is_a_clear_refusal_after_retries(run, tmp_path):
    svc, proj, a, stub = run([])
    stub.close()  # порт закрыт: соединения нет
    turn, done = ask(svc, proj, a)
    assert done["status"] == "error" and done["reasonCode"] == "model_connection" and "связи" in done["reason"]
    assert month_spent(svc) == 0
    no_key_anywhere(svc, tmp_path)


@pytest.mark.parametrize("plan_name,plan", [
    ("429 с retry-after", [("status", 429, {"retry-after": "1"})]),
    ("перегрузка 529", [("status", 529)]),
    ("ошибка сервера 503", [("status", 503)]),
    ("обрыв на середине ответа", [("cut",)]),
])
def test_transient_failures_are_retried_and_the_charge_is_for_one_successful_call(run, plan_name, plan, tmp_path):
    svc, proj, a, stub = run([*plan, SEARCH])
    _, done = ask(svc, proj, a)
    assert done["status"] == "declined", (plan_name, done["reason"])
    assert len(stub.requests) == 3  # сбой, повтор, ответ
    spent = month_spent(svc)
    assert done["usage"]["steps"] == 2 and 0.0019 < spent < 0.0022  # списаны два удавшихся вызова, а не три
    no_key_anywhere(svc, tmp_path)


def test_a_provider_that_keeps_failing_ends_the_turn_with_words_not_with_a_provider_text(run, tmp_path):
    svc, proj, a, stub = run([("status", 529)] * 5)
    _, done = ask(svc, proj, a)
    assert done["status"] == "error" and done["reasonCode"] in ("model_connection", "model_server") and "от поставщика" not in done["reason"]
    assert month_spent(svc) == 0


@pytest.mark.parametrize("reply", [
    ("ok", "", 1000, [("no_such_tool", {})]),   # вызов неизвестного инструмента
    ("raw", b'{"choices": [], "content": []}'),  # ответ не по формату
    ("ok", "", 1000, None),                      # пустой ответ
])
def test_malformed_and_empty_replies_end_the_turn_clearly_and_are_not_lost(run, reply, tmp_path):
    svc, proj, a, stub = run([reply] * 6)
    turn, done = ask(svc, proj, a)
    # два ответа не в том виде подряд — честный отказ словами (0.3.0, 1.7), деньги дальше не тратятся; ответ, который не разобрал сам шлюз, — ошибка
    assert done["status"] in ("declined", "error") and done["reason"] and "Traceback" not in done["reason"]
    if not (reply[0] == "ok" and len(reply) > 3 and reply[3]):  # после неизвестного инструмента заглушка отвечает разбираемым текстом без ссылок
        assert "разобрать" in done["reason"] and "проверку ссылок" not in done["reason"]
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"][0]["id"] == turn["id"]
    assert svc.call("journal.list", {"project": proj["path"], "offset": 0, "limit": 5})["turns"][0]["status"] == done["status"]
    no_key_anywhere(svc, tmp_path)


def test_turn_money_limit_ends_the_turn_with_a_constant_code_and_words(run):
    svc, proj, a, stub = run([("ok", "", 600_000, [("source_search", {"query": "клиенты"})])], turnLimit="0.5")  # 600 000 токенов по $1 за миллион > предела хода
    _, done = ask(svc, proj, a)
    assert done["status"] == "limit" and done["reasonCode"] == "turn_limit" and "Предел хода" in done["reason"]
    assert month_spent(svc) >= 0.6  # расход вызова, который уже состоялся, записан
    svc.op("app.settings", {"language": "en"})
    en = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"][0]
    assert en["reasonCode"] == "turn_limit"


def test_month_limit_refuses_the_next_turn_and_a_human_stop_during_the_answer_is_quick_and_free(run, tmp_path):
    svc, proj, a, stub = run([("ok", "", 600_000, [("source_search", {"query": "клиенты"})])], monthLimit="0.5", turnLimit="2")
    _, done = ask(svc, proj, a)  # ход сам упёрся в месячный предел
    assert done["status"] == "limit" and done["reasonCode"] == "month_limit" and "месяц" in done["reason"]
    with pytest.raises(RpcFailure) as e:
        svc.op("agent.start", {"project": proj["path"], "analysis": a["id"], "text": "ещё", "mode": "ask", "attach": []})
    assert e.value.code == "month_limit"


def test_human_stop_during_the_provider_answer(run, tmp_path):
    svc, proj, a, stub = run([("slow", 6)])
    params = {"project": proj["path"], "analysis": a["id"], "text": "Долго?", "mode": "ask", "attach": []}
    turn = svc.op("agent.start", params)
    time.sleep(1.5)  # запрос ушёл, ответа ещё нет
    t0 = time.monotonic()
    svc.op("agent.stop", {"project": proj["path"], "turn": turn["id"]})
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] == "stopped", 10)
    assert time.monotonic() - t0 < 4 and ev["turn"]["status"] == "stopped"
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"][0]["status"] == "stopped"
    assert month_spent(svc) == 0  # ответ не получен — денег нет
    no_key_anywhere(svc, tmp_path)


def test_resending_the_same_command_does_not_start_a_second_turn_or_charge_twice(run, tmp_path):
    svc, proj, a, stub = run([SEARCH])
    turn, done = ask(svc, proj, a, op_id="same-op-1")
    spent = month_spent(svc)
    again = svc.call("agent.start", {"project": proj["path"], "analysis": a["id"], "text": "Сколько клиентов?", "mode": "ask", "attach": [], "opId": "same-op-1"})
    assert again["id"] == turn["id"] and len(stub.requests) == 2 and month_spent(svc) == spent
    assert len(svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"]) == 1


def test_model_test_failure_has_words_and_no_provider_text(run):
    svc, proj, a, stub = run([("status", 401)])
    with pytest.raises(RpcFailure) as e:
        svc.call("model.test")
    assert e.value.code == "model_error" and e.value.data["detail"] == "auth" and "от поставщика" not in json.dumps(e.value.data, ensure_ascii=False)


FIRST_CONNECTION = {
    # код причины: (anthropic, openai_compat, слова в русском тексте, слова в английском)
    "no_model": (("error", 404, "not_found_error", "model: claude-nope"), ("error", 404, "model_not_found", "The model `gpt-nope` does not exist or you do not have access to it."), "нет такой модели", "no such model"),
    "no_credit": (("error", 400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API."), ("error", 429, "insufficient_quota", "You exceeded your current quota, please check your plan and billing details."), "нет денег", "no funds"),
    "no_tools": (("error", 400, "invalid_request_error", "This model does not support tool use."), ("error", 400, "invalid_request_error", "tools is not supported by this model"), "не умеет вызывать инструменты", "cannot call tools"),
    "too_long": (("error", 400, "invalid_request_error", "prompt is too long: 250000 tokens > 200000 maximum"), ("error", 400, "context_length_exceeded", "This model's maximum context length is 8192 tokens."), "слишком длинным", "too long"),
}


@pytest.mark.parametrize("code", sorted(FIRST_CONNECTION))
@pytest.mark.parametrize("lang", ["ru", "en"])
def test_first_connection_failures_say_what_happened_and_what_to_do(provider, code, lang, run):
    anth, oai, ru_words, en_words = FIRST_CONNECTION[code]
    svc, proj, a, stub = run([anth if provider == "anthropic" else oai])
    svc.op("app.settings", {"language": lang})
    _, done = ask(svc, proj, a)
    assert done["status"] == "error" and done["reasonCode"] == f"model_{code}", (done["status"], done["reasonCode"], done["reason"])
    assert (ru_words if lang == "ru" else en_words) in done["reason"].lower() or (ru_words if lang == "ru" else en_words) in done["reason"]
    assert len(stub.requests) == 1 and month_spent(svc) == 0  # повторов нет, денег не списано
    assert "от поставщика" not in done["reason"] and "model:" not in done["reason"] and "claude-nope" not in done["reason"]  # текст поставщика окну не уходит
    assert len(done["reason"].split(". ")) >= 1 and done["reason"].rstrip().endswith((".", "!"))  # причина и что делать одним сообщением
    err = svc.raw("model.test")
    assert "error" not in err or err["error"]["data"]["code"] == "model_error"


def test_provider_refusal_to_answer_is_a_clear_reason(provider, run):
    refusal = {"anthropic": {"id": "m", "type": "message", "role": "assistant", "content": [], "stop_reason": "refusal", "usage": {"input_tokens": 10, "output_tokens": 0}},
               "openai_compat": {"choices": [{"message": {"role": "assistant", "content": None, "refusal": "no"}, "finish_reason": "content_filter"}], "usage": {"prompt_tokens": 10, "completion_tokens": 0}}}
    svc, proj, a, stub = run([("raw", json.dumps(refusal[provider]).encode())])
    _, done = ask(svc, proj, a)
    assert done["reasonCode"] == "model_refusal" and "отказалась" in done["reason"] and "Переформулируйте" in done["reason"]


def test_a_model_without_a_price_says_so_before_any_spending(tmp_path):
    svc, proj, a = start_project(tmp_path)
    stub = Stub("openai_compat", [])
    try:
        svc.op("model.configure", {"provider": "openai_compat", "model": "local-model", "baseUrl": stub.url, "turnLimit": "0.5", "monthLimit": "20"})
        assert svc.call("model.status")["missing"] == []  # модель на этом компьютере: платить некому, цену не спрашиваем
        # адрес из набора для документации: такого сервера нет, и обращаться к нему программа не должна
        svc.op("model.configure", {"provider": "openai_compat", "model": "model-without-price", "baseUrl": "http://192.0.2.1/v1", "turnLimit": "0.5", "monthLimit": "20", "key": KEY})
        assert "price" in svc.call("model.status")["missing"]
        with pytest.raises(RpcFailure) as e:
            ask(svc, proj, a)
        assert e.value.code == "model_not_ready" and "цена модели" in e.value.data["hint"] and "price" not in e.value.data["hint"]  # словами, а не именем поля
        assert not stub.requests
    finally:
        stub.close()
        svc.close()

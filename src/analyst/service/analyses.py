"""Анализы: шаги, параметры, граф зависимостей, устаревание, выполнение, находки, «здесь так и надо».

Документ анализа — `analyses/<id>/analysis.yaml` и файлы `NN_имя.sql` (4.1, 4.3). Всё, что запускалось, лежит в `.local/runs/`
(результат, находки, отпечаток запроса): в git не идёт. Каждое изменение документа — запись «было → стало» для отмены.
"""

from __future__ import annotations

import hashlib
from analyst.text import M as _CatalogText
import contextlib
import contextvars
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from analyst.contracts import (
    STAGE0_CHECKS,
    AnalystError,
    Author,
    CheckRequest,
    CheckState,
    Finding,
    Limits,
    Query,
    worst_state,
)
from analyst.service import hidden as hidden_mod
from analyst.service import knowledge_svc as ks
from analyst.service import diag
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import yamlio
from analyst.service.errors import ServiceError, from_exception, render_error
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context
from analyst.service.util import cell, now, slug, unique, utc_z
from analyst.service import i18n
from analyst.service.i18n import T, unit_name

ANALYSIS_ORDER = ("format", "id", "title", "updated", "seq", "params", "steps")
STEP_ORDER = ("id", "name", "title", "kind", "source", "file", "text", "refs", "chart", "author", "reviewed", "accepted")
PARAM_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)(?:\.(?:start|end))?\s*\}\}")
_TITLED = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 15})


def check_title(check_id: str) -> str:
    """Название проверки на языке программы; неизвестный номер — как есть."""
    if check_id in ("isolation", "learning"):
        return T(f"s_check_{check_id}")
    tail = check_id.rsplit("-", 1)[-1]
    if "-" in check_id and tail.isdigit() and int(tail) in _TITLED:
        return T(f"s_check_{int(tail):02d}")
    return check_id
PARAM_TYPES = ("date_range", "list", "number", "text", "boolean")


# --- чтение и запись документа ---------------------------------------------------------------------------------------


def adir(aid: str) -> str:
    return f"analyses/{aid}"


def load(root: Path, aid: str) -> dict[str, Any]:
    text = pj.files_of(root).read(f"{adir(aid)}/analysis.yaml")
    if text is None:
        raise ServiceError("not_found", T("s_analyses_001"))
    try:
        doc = yamlio.load(text)
    except Exception:  # noqa: BLE001
        raise ServiceError("bad_request", T("s_analyses_002")) from None
    doc = doc if isinstance(doc, dict) else {}
    doc.setdefault("id", aid)
    doc.setdefault("title", aid)
    doc.setdefault("params", {})
    doc.setdefault("steps", [])
    doc.setdefault("seq", len(doc["steps"]))
    return doc


def dump(doc: dict[str, Any]) -> str:
    steps = [yamlio.ordered({k: v for k, v in s.items() if v not in (None, [], {})}, STEP_ORDER) for s in doc["steps"]]
    return yamlio.dump(yamlio.ordered({**doc, "format": 1, "steps": steps}, ANALYSIS_ORDER))


def save(ctx: Context, root: Path, doc: dict[str, Any], label: str, extra: dict[str, str | None] | None = None) -> None:
    doc["updated"] = now()
    changes: dict[str, str | None] = {f"{adir(doc['id'])}/analysis.yaml": dump(doc)}
    changes.update(extra or {})
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply(changes, label, now())
    pj.trust_store(ctx).refresh_if(root, was)


def copy_title(title: str, taken: set[str]) -> str:
    """«Название, копия», «Название, копия 2»: не длиннее 120 знаков и без совпадений."""
    low = {t.lower() for t in taken}
    n = 1
    while True:
        tail = str(T("s_copy_title", title="")) if n == 1 else str(T("s_copy_title_n", title="", n=n))
        got = title[: 120 - len(tail)].rstrip() + tail
        if got.lower() not in low:
            return got
        n += 1


def copy(ctx: Context, root: Path, aid: str, title: str | None = None) -> dict[str, Any]:
    """Копия анализа: шаги, запросы, параметры и графики. Разговор, согласия «Здесь так и надо» и посчитанное не переносятся: копию считают заново.
    Ответ агента копируется без ссылок на числа прежнего анализа, поэтому шаги с такими ссылками остаются в оригинале."""
    doc = load(root, aid)
    taken = {load(root, x)["title"] for x in list_ids(root)}
    title = (title or "").strip() or copy_title(doc["title"], taken)
    if len(title) > 120:
        raise ServiceError("bad_request", T("s_m_analysis_001"))
    new = {**{k: v for k, v in doc.items() if k != "forDashboard"}, "id": unique(slug(title, "analysis"), set(list_ids(root))), "title": title, "steps": []}
    extra: dict[str, str | None] = {}
    for s in doc["steps"]:
        if s.get("refs"):
            continue
        new["steps"].append({k: v for k, v in s.items() if k != "accepted"})
        if s.get("file"):
            extra[f"{adir(new['id'])}/{s['file']}"] = pj.files_of(root).read(f"{adir(aid)}/{s['file']}") or ""
    save(ctx, root, new, T("s_copy_label", title=title), extra)
    return new


def drop_orphan_runs(root: Path) -> None:
    """Посчитанное удалённых анализов убирается при открытии проекта: до этого «Отменить» возвращает анализ с числами."""
    import shutil

    base = root / ".local" / "runs"
    if not base.is_dir():
        return
    known = set(list_ids(root))  # папка удалённого анализа остаётся пустой: смотрим на файл анализа
    for d in base.iterdir():
        if d.is_dir() and not d.name.startswith("_") and d.name not in known:
            shutil.rmtree(d, ignore_errors=True)


def list_ids(root: Path) -> list[str]:
    files = pj.files_of(root)
    return [d for d in files.listdir("analyses") if files.exists(f"analyses/{d}/analysis.yaml")]


def cards(ctx: Context, root: Path) -> list[dict[str, Any]]:
    from analyst.service import dashboards as dsh

    out = []
    used = dsh.used_by(root)
    dash_ids = set(dsh.ids(root))
    for aid in list_ids(root):
        try:
            doc = load(root, aid)
            ctx_doc = pj.load_doc(root)
            with sql_memo():
                g = graph(root, doc)
                memo: dict[str, bool] = {}
                steps = [step_view(ctx, root, ctx_doc, doc, s, g, memo) for s in doc["steps"]]
        except ServiceError:
            continue
        from analyst.service import headline

        out.append({"id": aid, "title": doc["title"], "state": _worst([s["state"] for s in steps]), "stale": any(s["stale"] for s in steps),
                    "updatedAt": str(doc.get("updated", "")), "headline": headline.of_analysis(root, doc, steps),
                    "dashboards": used.get(aid, []), **({"forDashboard": doc["forDashboard"]} if doc.get("forDashboard") in dash_ids else {})})
    return sorted(out, key=lambda c: c["updatedAt"], reverse=True)


def dashboard_cards(root: Path) -> list[dict[str, Any]]:
    from analyst.service import dashboards

    with sql_memo():
        return dashboards.cards(root)


def create_demo(ctx: Context, root: Path, language: str) -> None:
    ru = language == "ru"
    aid = "first"
    doc = {
        "id": aid, "title": T("s_analyses_003") if ru else "First analysis", "params": {}, "steps": [{
            "id": "s1", "name": "intro", "title": T("s_analyses_004") if ru else "Where to start", "kind": "text",
            "text": (T("s_analyses_005")
                     if ru else "Connect a PostgreSQL database or a file, press Learn and ask a question. Every number opens a passport: query, checks and assumptions."),
            "author": "user", "reviewed": True,
        }], "seq": 1,
    }
    save(ctx, root, doc, T("s_analyses_006"))


# --- параметры -------------------------------------------------------------------------------------------------------


def params_view(doc: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for name, p in doc["params"].items():
        t = p.get("type", "text")
        value: Any = ({"start": str(p.get("start")), "end": str(p.get("end")), **({"preset": p["preset"]} if p.get("preset") else {})}
                      if t == "date_range" else p.get("value"))
        item = {"name": name, "type": t, "value": value}
        if p.get("label"):
            item["label"] = p["label"]
        if p.get("options"):
            item["options"] = list(p["options"])
        out.append(item)
    return out


def params_store(params: list[dict[str, Any]], presets: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in params:
        name, t, v = p["name"], p["type"], p["value"]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ServiceError("bad_param", T("s_analyses_007", name=name, lb="{", rb="}"),
                               T("s_analyses_008"))
        if name in out:
            raise ServiceError("bad_param", T("s_analyses_009", name=name))
        if t not in PARAM_TYPES:
            raise ServiceError("bad_param", T("s_analyses_010", t=t))
        entry: dict[str, Any] = {"type": t}
        if t == "date_range":
            try:
                s, e = date.fromisoformat(v["start"]), date.fromisoformat(v["end"])
            except (KeyError, TypeError, ValueError):
                raise ServiceError("bad_param", T("s_analyses_011", name=name)) from None
            if e <= s:
                raise ServiceError("bad_param", T("s_analyses_012", name=name))
            entry.update(start=s.isoformat(), end=e.isoformat())
            if v.get("preset") is not None:
                from analyst.service import presets as pr

                if not presets:
                    raise ServiceError("bad_param", T("s_preset_only_dashboard", name=name))
                if v["preset"] not in pr.IDS:
                    raise ServiceError("bad_param", T("s_preset_bad", preset=str(v["preset"])[:40]))
                entry["preset"] = v["preset"]
        elif t == "list":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ServiceError("bad_param", T("s_analyses_013", name=name))
            entry["value"] = v
        elif t == "number":
            if isinstance(v, bool) or not isinstance(v, int | float):
                raise ServiceError("bad_param", T("s_analyses_014", name=name))
            entry["value"] = v
        elif t == "boolean":
            if not isinstance(v, bool):
                raise ServiceError("bad_param", T("s_analyses_015", name=name))
            entry["value"] = v
        else:
            if not isinstance(v, str):
                raise ServiceError("bad_param", T("s_analyses_016", name=name))
            entry["value"] = v
        if p.get("label"):
            label = str(p["label"]).strip()
            if len(label) > 80:
                raise ServiceError("bad_param", T("s_analyses_017", name=name))
            if label:
                entry["label"] = label
        if p.get("options"):
            entry["options"] = list(p["options"])
        out[name] = entry
    return out


def bound_params(doc_params: dict[str, Any], sql: str) -> dict[str, Any]:
    """Значения параметров для запроса: только те, что названы в тексте. В текст значения не вклеиваются."""
    from analyst.contracts import DateRange

    out: dict[str, Any] = {}
    for name in dict.fromkeys(PARAM_RE.findall(sql)):
        p = doc_params.get(name)
        if p is None:
            raise ServiceError("bad_param", T("s_analyses_018", name=name, lb="{", rb="}"), T("s_analyses_019"))
        t = p["type"]
        if t == "date_range":
            out[name] = DateRange(date.fromisoformat(str(p["start"])), date.fromisoformat(str(p["end"])))
        elif t == "list":
            out[name] = tuple(str(x) for x in p["value"])
        elif t == "number":
            v = p["value"]
            out[name] = v if isinstance(v, int) else Decimal(str(v))
        elif t == "value":  # значение фильтра дашборда: уже приведено к типу колонки (`dfilter.typed`)
            out[name] = p["value"]
        else:
            out[name] = p["value"]
    return out


# --- шаги: чтение, отпечатки, зависимости --------------------------------------------------------------------------


_SQL_MEMO: contextvars.ContextVar[dict[tuple[str, str, str], str] | None] = contextvars.ContextVar("sql_memo", default=None)


@contextlib.contextmanager
def sql_memo():
    """На время одного образа (шаги, карточки) тексты запросов читаются с диска по одному разу."""
    token = _SQL_MEMO.set({})
    try:
        yield
    finally:
        _SQL_MEMO.reset(token)


def sql_of(root: Path, aid: str, step: dict[str, Any]) -> str:
    if step.get("kind") != "sql" or not step.get("file"):
        return ""
    memo = _SQL_MEMO.get()
    key = (str(root), aid, step["file"])
    if memo is not None and key in memo:
        return memo[key]
    text = pj.files_of(root).read(f"{adir(aid)}/{step['file']}") or ""
    if memo is not None:
        memo[key] = text
    return text


_TABLES_OF: dict[str, frozenset[str]] = {}


def _tables_in(sql: str) -> frozenset[str]:
    """Имена таблиц запроса (разбор дорогой, а ответ зависит только от текста): помнится."""
    hit = _TABLES_OF.get(sql)
    if hit is not None:
        return hit
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(PARAM_RE.sub("0", sql), read="duckdb")
        found = frozenset(t.name.lower() for t in tree.find_all(exp.Table)) if tree is not None else frozenset()
    except Exception:  # noqa: BLE001
        found = frozenset()
    if len(_TABLES_OF) > 4000:
        _TABLES_OF.clear()
    _TABLES_OF[sql] = found
    return found


def deps_of(sql: str, step: dict[str, Any], names: set[str]) -> list[str]:
    """От каких шагов этого анализа зависит местный шаг: имена шагов, названные в запросе как таблицы."""
    if step.get("source") != "local" or not sql:
        return []
    return sorted(_tables_in(sql) & {n.lower() for n in names} - {step["name"].lower()})


def graph(root: Path, doc: dict[str, Any]) -> dict[str, list[str]]:
    """id шага -> id шагов, от которых он зависит."""
    by_name = {s["name"].lower(): s["id"] for s in doc["steps"]}
    names = set(by_name)
    g: dict[str, list[str]] = {}
    for s in doc["steps"]:
        g[s["id"]] = [by_name[n] for n in deps_of(sql_of(root, doc["id"], s), s, names)]
    return g


def check_cycles(g: dict[str, list[str]]) -> None:
    state: dict[str, int] = {}

    def visit(n: str) -> None:
        if state.get(n) == 1:
            raise ServiceError("bad_request", T("s_analyses_020"), T("s_analyses_021"))
        if state.get(n) == 2:
            return
        state[n] = 1
        for m in g.get(n, ()):
            visit(m)
        state[n] = 2

    for n in g:
        visit(n)


def order_for(doc: dict[str, Any], g: dict[str, list[str]], wanted: set[str]) -> list[str]:
    """Порядок выполнения: зависимости раньше, иначе как в документе."""
    out: list[str] = []
    seen: set[str] = set()

    def add(n: str) -> None:
        if n in seen:
            return
        seen.add(n)
        for m in g.get(n, ()):
            if m in wanted:
                add(m)
        out.append(n)

    for s in doc["steps"]:
        if s["id"] in wanted:
            add(s["id"])
    return out


def runs_path(root: Path, aid: str, sid: str) -> Path:
    return root / ".local" / "runs" / aid / f"{sid}.json"


def read_run(root: Path, aid: str, sid: str, *, raw: bool = False) -> dict[str, Any] | None:
    p = runs_path(root, aid, sid)
    if p.is_file():
        try:
            run = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return None
        for f in (() if raw else run.get("findings") or ()):  # слова находок на нынешнем языке программы
            for k in ("message", "fix"):
                if isinstance(f.get(k), dict):
                    f[k] = i18n.render_stored(f[k])
        return run
    return None


KV = 2  # как считается отпечаток знаний: 2 — по таблицам запроса; нет — по всему проекту (версии до 0.2.1)


def step_dialect(step: dict[str, Any]) -> str:
    return "duckdb" if step.get("source") == "local" else "postgres"


def fingerprint(root: Path, doc: dict[str, Any], step: dict[str, Any], g: dict[str, list[str]], with_knowledge: bool = True, kv: int = KV) -> str:
    sql = sql_of(root, doc["id"], step)
    used = {n: doc["params"].get(n) for n in dict.fromkeys(PARAM_RE.findall(sql))}
    deps = {}
    for d in g.get(step["id"], ()):
        run = read_run(root, doc["id"], d)
        deps[d] = (run or {}).get("ref")
    tz = pj.load_doc(root).get("timezone", "UTC")  # границы суток зависят от пояса проекта
    from analyst.service import file_svc

    file_fps = file_svc.file_fingerprints(root)  # замена файла делает местные шаги устаревшими
    blob = json.dumps({"sql": sql, "source": step.get("source"), "params": used, "deps": deps, "tz": tz,
                       "files": file_fps if step.get("source") == "local" else None,
                       **({"k": ks.tables_fp(root, sql, step_dialect(step)) if kv == KV else ks.knowledge_fp(root)} if with_knowledge else {})},
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]


def _current(root: Path, doc: dict[str, Any], step: dict[str, Any], g: dict[str, list[str]], run: dict[str, Any]) -> bool:
    """Посчитан ли запуск при нынешних запросе, параметрах и знаниях (отпечаток сравнивается тем способом, каким он записан)."""
    return run.get("fingerprint") == fingerprint(root, doc, step, g, kv=int(run.get("kv") or 1))


def adopt_legacy_runs(root: Path) -> None:
    """Перед первой записью знаний новым порядком: результаты прежних версий, которые сейчас не устарели, переводятся на отпечаток по своим
    таблицам. Иначе изучение любой новой таблицы разом объявило бы устаревшим всё, что посчитано раньше."""
    from analyst.service import dashboards as dsh

    done = root / ".local" / "runs" / "kv2"
    if done.exists():
        return
    for aid in list_ids(root):
        try:
            doc = load(root, aid)
            g = graph(root, doc)
        except ServiceError:
            continue
        for st in doc["steps"]:
            run = read_run(root, aid, st["id"], raw=True) if st.get("kind") == "sql" else None
            if run and run.get("kv") is None and run.get("fingerprint") not in (None, "selection") and _current(root, doc, st, g, run):
                write_json_atomic(runs_path(root, aid, st["id"]), {**run, "fingerprint": fingerprint(root, doc, st, g), "kv": KV})
    dsh.adopt_legacy_tiles(root)
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text("", encoding="utf-8")


def sql_fingerprint(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()[:16]


def is_stale(root: Path, doc: dict[str, Any], step: dict[str, Any], g: dict[str, list[str]], memo: dict[str, bool] | None = None) -> bool:
    """Нужен ли запуск: ещё не запускался, запрос, параметры или зависимости изменились. Окну отдаётся `stale` только у запускавшегося."""
    if step.get("kind") != "sql":
        return False
    memo = memo if memo is not None else {}
    if step["id"] in memo:
        return memo[step["id"]]
    memo[step["id"]] = True  # защита от кругов
    run = read_run(root, doc["id"], step["id"])
    stale = run is None or not _current(root, doc, step, g, run)
    if not stale:
        by_id = {s["id"]: s for s in doc["steps"]}
        stale = any(is_stale(root, doc, by_id[d], g, memo) for d in g.get(step["id"], ()) if d in by_id)
    memo[step["id"]] = stale
    return stale


def stale_reason(root: Path, doc: dict[str, Any], step: dict[str, Any], g: dict[str, list[str]]) -> str | None:
    """Почему шаг устарел: «knowledge» — изменилось знание, остальное прежнее; «changed» — запрос, параметры, данные, зависимости."""
    run = read_run(root, doc["id"], step["id"])
    if run is None or step.get("kind") != "sql":
        return None
    if _current(root, doc, step, g, run):
        by_id = {s["id"]: s for s in doc["steps"]}
        for d in g.get(step["id"], ()):
            if d in by_id and is_stale(root, doc, by_id[d], g):
                return stale_reason(root, doc, by_id[d], g)
        return None
    return "knowledge" if run.get("fp0") == fingerprint(root, doc, step, g, False) else "changed"


# --- находки и состояния --------------------------------------------------------------------------------------------


_LOCAL_NAMES: dict[str, tuple[Any, frozenset[str]]] = {}


def local_table_names(root: Path) -> frozenset[str]:
    """Имена таблиц источников-файлов проекта (внутри они «main.имя», человеку схема не нужна)."""
    p = root / "project.yaml"
    try:
        st = p.stat()
    except OSError:
        return frozenset()
    key = (st.st_mtime_ns, st.st_size)
    cached = _LOCAL_NAMES.get(str(root))
    if cached and cached[0] == key:
        return cached[1]
    try:
        names = frozenset(str(e["table"]) for e in pj.load_doc(root).get("sources", []) if e.get("type") == "file" and e.get("table"))
    except ServiceError:
        names = frozenset()
    _LOCAL_NAMES[str(root)] = (key, names)
    return names


def human_names(root: Path, text: Any) -> Any:
    """Для человека таблица файла называется «sales», а не «main.sales»; в SQL и внутри ничего не меняется. PostgreSQL остаётся со схемой."""
    if isinstance(text, _CatalogText):
        text = i18n.text(text)  # слова каталога — на нынешнем языке, а не на языке по умолчанию
    if not isinstance(text, str) or "main." not in text:
        return text
    names = local_table_names(root)
    if not names:
        return text
    pattern = r"(?<![\w.])main\.(?=(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?!\w))"
    return re.sub(pattern, "", text)


_TABLE_NAMES: dict[str, tuple[Any, dict[str, str]]] = {}


def local_table_map(root: Path) -> dict[str, str]:
    """Таблица файла -> имя источника, как его видит человек («rentals» -> «Прокат»)."""
    p = root / "project.yaml"
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (st.st_mtime_ns, st.st_size)
    cached = _TABLE_NAMES.get(str(root))
    if cached and cached[0] == key:
        return cached[1]
    try:
        out = {str(e["table"]): str(e["name"]) for e in pj.load_doc(root).get("sources", []) if e.get("type") == "file" and e.get("table") and e.get("name")}
    except ServiceError:
        out = {}
    _TABLE_NAMES[str(root)] = (key, out)
    return out


def human_text(root: Path, text: Any) -> Any:
    """Текст находки, вопроса или факта для человека: без служебной схемы, а таблица файла называется именем источника: в «Прокат» 90 строк, а не в rentals.
    Для списков таблиц и самого SQL не применяется (там нужны настоящие имена)."""
    if not isinstance(text, str):
        return text
    if isinstance(text, _CatalogText):
        text = i18n.text(text)
    text = human_names(root, text)
    for table, name in sorted(local_table_map(root).items(), key=lambda kv: -len(kv[0])):
        if table.lower() != name.lower() and table in text:
            text = re.sub(rf"(?<![\w.\"'«]){re.escape(table)}(?![\w(\"'»])", f"«{name}»", text)
    return text


_OPEN_IDS: dict[str, tuple[str, frozenset[str]]] = {}


def open_question_ids(root: Path) -> frozenset[str]:
    """Идентификаторы вопросов ядра, которые сейчас открыты (нет ответа). Кэш по отпечатку знаний: ответ или его отмена сбрасывают его сами."""
    from analyst.service import knowledge_svc as ks

    fp = ks.knowledge_fp(root)
    hit = _OPEN_IDS.get(str(root))
    if hit and hit[0] == fp:
        return hit[1]
    ids = frozenset(q.id for q in ks.open_questions(root))
    _OPEN_IDS[str(root)] = (fp, ids)
    return ids


def finding_question(f: dict[str, Any], root: Path | None) -> str | None:
    q = (f.get("evidence") or {}).get("question")
    return q if root is not None and isinstance(q, str) and q in open_question_ids(root) else None


def finding_view(f: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    out = {"id": f["id"], "result": f["result"], "title": check_title(f["id"]), "message": human_text(root, f.get("message", "")) if root else f.get("message", ""),
           "fix": human_text(root, f.get("fix", "")) if root else f.get("fix", "")}
    q = finding_question(f, root)
    if q:
        out["question"] = q
    return out


def accepted_valid(step: dict[str, Any], sql: str) -> list[dict[str, Any]]:
    fp = sql_fingerprint(sql)
    return [a for a in step.get("accepted") or [] if a.get("fp") == fp]


def _worst(states: list[str]) -> str:
    order = ["clean", "accepted", "not_checked", "warning", "blocked"]
    return max(states, key=order.index) if states else "not_checked"


def effective_state(findings: list[dict[str, Any]], accepted: list[dict[str, Any]]) -> str:
    ok = {a["check"] for a in accepted}
    states = []
    for f in findings:
        if f["result"] == "warning" and f["id"] in ok:
            states.append("accepted")
        else:
            states.append(f["result"])
    return _worst(states) if states else "not_checked"


def chain_order(g: dict[str, list[str]], sid: str) -> list[str]:
    """Шаг и всё, от чего он зависит, зависимости раньше (сам шаг последний)."""
    out: list[str] = []
    seen: set[str] = set()

    def visit(x: str) -> None:
        if x in seen:
            return
        seen.add(x)
        for d in g.get(x, ()):
            visit(d)
        out.append(x)

    visit(sid)
    return out


def own_state(root: Path, aid: str, step: dict[str, Any], run: dict[str, Any] | None) -> tuple[str, list[dict[str, Any]]]:
    accepted = accepted_valid(step, sql_of(root, aid, step)) if step.get("kind") == "sql" and step.get("file") else []
    if run is None:
        return "not_checked", accepted
    if run.get("error"):
        return "blocked", accepted
    return effective_state(run["findings"], accepted), accepted


def worst_in_chain(root: Path, aid: str, steps: list[dict[str, Any]], run_of: Any) -> dict[str, Any]:
    """Худшее состояние по цепочке (при равенстве — раньше по порядку, то есть ближе к источнику). `steps` — зависимости раньше."""
    order = ["clean", "accepted", "not_checked", "warning", "blocked"]
    best: dict[str, Any] | None = None
    for st in steps:
        run = run_of(st)
        state, acc = own_state(root, aid, st, run)
        if best is None or order.index(state) > order.index(best["state"]):
            best = {"state": state, "step": st, "run": run, "accepted": acc}
    return best or {"state": "not_checked", "step": None, "run": None, "accepted": []}


def reason_of(info: dict[str, Any]) -> str:
    run = info["run"]
    if run is None:
        return T("s_analyses_022")
    if run.get("error"):
        return (render_error(run["error"]) or {}).get("message", T("s_analyses_023"))
    return verdict(info["state"], run["findings"], info["accepted"])


def describe(info: dict[str, Any], own_id: str) -> tuple[str, str]:
    """Состояние и причина числа по цепочке. Одна функция для плитки, паспорта, выгрузки и ответа агента."""
    state = info["state"]
    if state == "clean":
        return state, ""
    step = info["step"]
    head = f"{T('s_step_head', title=step.get('title') or step['name'])} " if step is not None and step.get("kind") == "sql" and step["id"] != own_id else ""
    reason = reason_of(info)
    if state == "accepted":
        why = "; ".join(a["reason"] for a in info["accepted"] if a.get("reason"))
        base = pool_reason(state, info["run"]["findings"] if info["run"] else [], info["accepted"])
        reason = T("s_analyses_024", reason=base) + (T("s_analyses_025", why=why) if why else "")
    return state, head + reason


def number_state(root: Path, aid: str, sid: str, run: dict[str, Any] | None = None, *, doc: dict[str, Any] | None = None,
                g: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Состояние числа результата `aid/sid` по всей цепочке шагов, из которых он получен.
    Анализ — по графу, плитка (`_dash`) — по составу цепочки, записанному при расчёте, ответ агента (`_agent`) — по самому запросу."""
    run = run if run is not None else read_run(root, aid, sid)
    if run is None:
        return {"state": "not_checked", "reason": T("s_analyses_026"), "info": None}
    steps: list[dict[str, Any]]
    run_of: Any
    own_id = sid
    if aid == "_agent":
        steps, run_of, doc_id = [{"id": sid, "name": sid, "kind": "sql"}], (lambda st: run), "_agent"
    elif aid in ("_dash", "_live"):
        meta = run.get("chain")
        if not meta:
            steps, run_of, doc_id = [{"id": sid, "name": sid, "kind": "sql"}], (lambda st: run), "_agent"
        else:
            adoc = load(root, meta["analysis"])
            by_id = {x["id"]: x for x in adoc["steps"]}
            keys = {m["id"]: (m.get("aid", "_dash"), m["key"]) for m in meta["members"]}
            steps = [by_id[m["id"]] for m in meta["members"] if m["id"] in by_id]
            run_of = lambda st: read_run(root, *keys[st["id"]])  # noqa: E731
            doc_id, own_id = adoc["id"], meta["step"]
    else:
        adoc = doc if doc is not None else load(root, aid)
        by_id = {x["id"]: x for x in adoc["steps"]}
        g = g if g is not None else graph(root, adoc)
        steps = [by_id[i] for i in chain_order(g, sid) if i in by_id]
        run_of = lambda st: read_run(root, aid, st["id"])  # noqa: E731
        doc_id = aid
    info = worst_in_chain(root, doc_id, steps, run_of)
    state, reason = describe(info, own_id)
    reason = human_names(root, humanize(reason, steps))
    calc = run.get("calc")
    if calc and any(run_of(st) is None for st in steps):  # часть цепочки потеряна: состояние на момент расчёта не смягчается
        return {"state": calc["state"], "reason": human_text(root, calc["reason"]), "info": info}
    return {"state": state, "reason": human_text(root, reason), "info": info}


def humanize(text: str, steps: list[dict[str, Any]]) -> str:
    """Внутреннее имя шага (оно же имя таблицы) в причине заменяется названием, которое видит человек."""
    for st in sorted(steps, key=lambda x: -len(x.get("name", ""))):
        name, title = st.get("name"), st.get("title")
        if name and title and name != title and name in text:
            text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", f"«{title}»", text)
    return text


def store_calc(root: Path, aid: str, sid: str) -> None:
    """Записывает с результатом его состояние по цепочке на момент расчёта (устаревание его не смягчает)."""
    run = read_run(root, aid, sid, raw=True)  # сырой: при записи обратно ключи слов не должны превратиться в готовые строки
    if run is None or run.get("error"):
        return
    ns = number_state(root, aid, sid, run)
    run["calc"] = {"state": ns["state"], "reason": ns["reason"], "lang": i18n.lang()}
    write_json_atomic(runs_path(root, aid, sid), run)


def first_sentence(text: str) -> str:
    text = " ".join(text.split())
    m = re.search(r"(?<=[.!?])\s", text)
    out = text[: m.start()] if m else text
    return out.rstrip(".")


def pool_reason(state: str, findings: list[dict[str, Any]], accepted: list[dict[str, Any]]) -> str:
    """Причина одним предложением из самой важной находки (для принятого — из принятых предупреждений)."""
    rank = {"blocked": 3, "warning": 2, "not_checked": 1}
    ok = {a["check"] for a in accepted or []}
    pool = [f for f in findings or [] if f["result"] in rank and not (f["result"] == "warning" and f["id"] in ok)]
    if state == "accepted":
        pool = [f for f in findings or [] if f["result"] == "warning" and f["id"] in ok]
    pool.sort(key=lambda f: -rank.get(f["result"], 0))
    reason = first_sentence(pool[0].get("message", "")) if pool else ""
    if not reason and pool:
        reason = check_title(pool[0]["id"])
    return reason


def verdict(state: str, findings: list[dict[str, Any]] | None = None, accepted: list[dict[str, Any]] | None = None) -> str:
    """Причина одним предложением — из самой важной находки, а не общая фраза."""
    if state == "clean":
        return T("s_analyses_027")
    reason = pool_reason(state, findings or [], accepted or [])
    if state == "accepted":
        return T("s_analyses_028", reason=reason) if reason else T("s_analyses_029")
    return reason or T("s_analyses_030")


def passport_verdict(state: str, stale: bool, stale_reason: str | None, reason: str) -> str:
    """Слова под числом, согласованные с состоянием и устареванием. Устаревшее число никогда не «чисто»: рядом с пустой точкой нет слов
    про пройденные проверки. Состояния с находками (предупреждение, запрет, не проверено) называют свою причину и устаревшее число."""
    if stale and state in ("clean", "accepted"):
        return str(T("s_verdict_stale_knowledge" if stale_reason == "knowledge" else "s_verdict_stale_changed"))
    return reason or str(verdict(state))


def result_info(run: dict[str, Any]) -> dict[str, Any]:
    cols = [{"name": c["name"], "type": c["type"], "unit": unit_name(c.get("unit")), "hidden": bool(c.get("hidden")),
             **{k: c[k] for k in ("unitKey", "dateStep", "additive") if c.get(k)}} for c in run["columns"]]
    return {"ref": run["ref"], "columns": cols, "rows": run["rows"], "truncated": run["truncated"],
            "executedAt": utc_z(run["executedAt"]), "durationMs": run["durationMs"]}


def step_view(ctx: Context, root: Path, project_doc: dict[str, Any], doc: dict[str, Any], step: dict[str, Any],
              g: dict[str, list[str]] | None = None, memo: dict[str, bool] | None = None) -> dict[str, Any]:
    g = g if g is not None else graph(root, doc)
    sql = sql_of(root, doc["id"], step)
    base: dict[str, Any] = {
        "id": step["id"], "name": step["name"], "title": step.get("title") or step["name"], "kind": step["kind"],
        "author": step.get("author", "user"), "reviewed": bool(step.get("reviewed", True)),
    }
    if step["kind"] == "text":
        base.update(text=step.get("text", ""), stale=False, state="clean", findings=[], result=None, accepted=[])
        if step.get("refs"):
            base["refs"], base["state"] = _enriched_refs(root, step["refs"])
            stale_refs = _stale_refs(root, step["refs"])  # текст устаревает вместе с числами, на которые ссылается
            if stale_refs:
                base["stale"], base["staleReason"] = True, stale_refs
    else:
        run = read_run(root, doc["id"], step["id"])
        findings = [finding_view(f, root) for f in (run or {}).get("findings", [])]
        accepted = accepted_valid(step, sql)
        base.update(sql=sql, source=step.get("source"), stale=bool(run) and is_stale(root, doc, step, g, memo), findings=findings,
                    accepted=[{"check": a["check"], "reason": a["reason"], "at": a["at"]} for a in accepted])
        if run and run.get("error"):
            base["state"], base["result"], base["error"] = "blocked", None, render_error(run["error"])
        elif run:
            base["state"], base["result"] = effective_state(run["findings"], accepted), result_info(run)
        else:
            base["state"], base["result"] = "not_checked", None
        if run and not run.get("error"):  # состояние числа — по всей цепочке, одной функцией с плиткой, паспортом и выгрузкой
            ns = number_state(root, doc["id"], step["id"], run, doc=doc, g=g)
            origin = (ns["info"] or {}).get("step")
            base["state"] = ns["state"]
            rank = ["clean", "accepted", "not_checked", "warning", "blocked"]
            own_state_, _acc = own_state(root, doc["id"], step, run)
            if origin is not None and origin["id"] != step["id"] and rank.index(ns["state"]) > rank.index(own_state_):
                base["findings"] = [{"id": "dep", "result": ns["state"], "title": T("s_analyses_031"), "message": ns["reason"],
                                     "fix": T("s_analyses_032")}, *findings]
    if base.get("stale") and "staleReason" not in base:
        base["staleReason"] = stale_reason(root, doc, step, g) or "changed"
    if step.get("chart"):
        from analyst.service import look

        base["chart"] = look.read_chart(step["chart"])
    return base


def _stale_refs(root: Path, refs: dict[str, Any]) -> str | None:
    """Причина устаревания текста: хоть одно число, на которое он ссылается, устарело (знание важнее простого изменения)."""
    from analyst.service import results as rs

    reasons: list[str] = []
    for r in refs.values():
        try:
            aid, sid = locate(root, r["result"])
            stale, why = rs.stale_of(root, aid, sid)
        except Exception:  # noqa: BLE001 - результата уже нет: число без проверки, состояние покажет это
            continue
        if stale:
            reasons.append(why or "changed")
    if not reasons:
        return None
    return "knowledge" if "knowledge" in reasons else reasons[0]


def _enriched_refs(root: Path, refs: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Числа текста ответа с текущим значением и состоянием; состояние текста — худшее из состояний чисел."""
    from analyst.service.util import fmt_value as format_value
    from analyst.service import results as rs

    out: dict[str, Any] = {}
    states: list[str] = []
    for name, r in refs.items():
        item = {"result": r["result"], "column": r["column"], "key": dict(r.get("key") or {})}
        try:
            aid, sid = locate(root, r["result"])
            run = read_run(root, aid, sid)
            table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
            from analyst.service import columns as colsvc

            tz = colsvc.run_tz(root, run)
            value = colsvc.read(table.slice(rs.find_row(table, item["key"], tz), 1), [r["column"]], tz)[0][0]
            item.update(value=cell(value), display=format_value(value), unit=None, state=rs.ref_state(root, r["result"]))
        except Exception:  # noqa: BLE001 - результата уже нет: число без проверки не называется проверенным
            item.update(value=None, display="", unit=None, state="not_checked")
        states.append(item["state"])
        out[name] = item
    return out, (_worst(states) if states else "clean")


def analysis_view(ctx: Context, root: Path, doc: dict[str, Any]) -> dict[str, Any]:
    pdoc = pj.load_doc(root)
    with sql_memo():
        g = graph(root, doc)
        memo: dict[str, bool] = {}
        steps = [step_view(ctx, root, pdoc, doc, s, g, memo) for s in doc["steps"]]
    return {
        "id": doc["id"], "title": doc["title"], "params": params_view(doc), "steps": steps,
        "state": _worst([s["state"] for s in steps]), "stale": any(s["stale"] for s in steps),
        "conversation": __import__("analyst.service.agent_svc", fromlist=["load_turns"]).load_turns(root, doc["id"]),
    }


def check_source(pdoc: dict[str, Any], source: str | None) -> str:
    if source == "local":
        return "local"
    pg = [e for e in sv.entries(pdoc) if e.get("type") == "postgres"]
    if source is None:
        if len(pg) == 1:
            return pg[0]["id"]
        raise ServiceError("bad_request", T("s_analyses_033"), T("s_analyses_034"))
    sv.find(pdoc, source)
    return source


def _graph_with(root: Path, doc: dict[str, Any], extra: dict[str, str | None]) -> dict[str, list[str]]:
    """Граф зависимостей с ещё не записанными текстами запросов."""
    names = {s["name"].lower() for s in doc["steps"]}
    by_name = {s["name"].lower(): s["id"] for s in doc["steps"]}
    g: dict[str, list[str]] = {}
    for s in doc["steps"]:
        sql = ""
        if s["kind"] == "sql":
            rel = f"{adir(doc['id'])}/{s['file']}"
            sql = extra[rel] if rel in extra and extra[rel] is not None else sql_of(root, doc["id"], s)
        g[s["id"]] = [by_name[n] for n in deps_of(sql, s, names)]
    return g


def check_chart(chart: dict[str, Any], columns: list[dict[str, Any]] | None = None, *, from_model: bool = False) -> dict[str, Any]:
    """Строгая проверка графика (`look.check_chart`): заливка таблицы, оформление, границы осей, проценты и единица. Возвращает график для записи."""
    from analyst.service import look

    return look.check_chart(chart, columns, from_model=from_model)


def apply_draft(ctx: Context, root: Path, aid: str, d: dict[str, Any], author: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Создаёт или меняет шаг по черновику. Возвращает документ анализа и шаг. События шлёт вызывающий."""
    from analyst.service.util import ident

    pdoc = pj.load_doc(root)
    doc = load(root, aid)
    steps: list[dict[str, Any]] = doc["steps"]
    extra: dict[str, str | None] = {}
    existing = next((s for s in steps if s["id"] == d.get("id")), None) if d.get("id") else None
    if d.get("id") and existing is None:
        raise ServiceError("not_found", T("s_analyses_035"))
    if existing is None:
        seq = int(doc.get("seq", len(steps))) + 1
        doc["seq"] = seq
        title = (d.get("title") or "").strip() or T("s_analyses_036", seq=seq)
        taken_names = {s["name"] for s in steps}
        step: dict[str, Any] = {
            "id": unique(f"s{seq}", {s["id"] for s in steps}), "name": unique(ident(title, f"step{seq}"), taken_names),
            "title": title, "kind": d["kind"], "author": author, "reviewed": author == "user",
        }
        pos = len(steps)
        if "after" in d:
            if d["after"] is None:
                pos = 0
            else:
                idx = next((i for i, s in enumerate(steps) if s["id"] == d["after"]), None)
                if idx is None:
                    raise ServiceError("not_found", T("s_analyses_037"))
                pos = idx + 1
        if d["kind"] == "sql":
            step["file"] = f"{seq:02d}_{step['name']}.sql"
        steps.insert(pos, step)
    else:
        step = existing
        if "title" in d and d["title"].strip():
            step["title"] = d["title"].strip()
        if d["kind"] != step["kind"]:
            raise ServiceError("bad_request", T("s_analyses_038"))
        if step.get("author") == "agent" and author == "user":
            step["author"] = "agent_edited_by_user"
    if step["kind"] == "text":
        if "text" in d:
            step["text"] = d["text"]
        elif existing is None:
            raise ServiceError("bad_request", T("s_analyses_039"))
    else:
        sql = d.get("sql")
        if existing is None and sql is None:
            sql = ""  # пустой черновик сохраняется: окно открывает пустой редактор
        if "source" in d or existing is None:
            step["source"] = check_source(pdoc, d.get("source", step.get("source")))
        if sql is not None:
            old = sql_of(root, doc["id"], step)
            if sql != old or existing is None:
                extra[f"{adir(doc['id'])}/{step['file']}"] = sql if sql.endswith("\n") else sql + "\n"
                step["accepted"] = []  # «здесь так и надо» снимается при изменении запроса
                if step.get("author") != "user":
                    step["reviewed"] = False
    if "chart" in d:
        if d["chart"] is None:
            step.pop("chart", None)
        else:
            run0 = read_run(root, doc["id"], step["id"]) if existing is not None else None
            step["chart"] = check_chart(d["chart"], (run0 or {}).get("columns"), from_model=author == "agent")
    if "pick" in d:  # выбор кнопками на дашборде (`tile_svc`): окну и агенту это поле недоступно
        step["pick"] = d["pick"]
    g = _graph_with(root, doc, extra)
    check_cycles(g)
    save(ctx, root, doc, T("s_analyses_040", title=step['title']), extra)
    return doc, step


# --- проверка текста запроса без выполнения ------------------------------------------------------------------------


class _EmptyKnowledge:
    def tables(self) -> tuple[()]:
        return ()

    def facts(self, table: str | None = None) -> tuple[()]:
        return ()

    def search(self, text: str, limit: int = 20) -> tuple[()]:
        return ()


class TzKnowledge:
    """Знания с поясом проекта (`project_timezone`): без него Ч-15 о смещении времени всегда «не проверено». Остальное — как у основы."""

    def __init__(self, base: Any, tz: str | None) -> None:
        self._base = base
        self.project_timezone = tz

    def tables(self) -> Any:
        return self._base.tables()

    def facts(self, table: str | None = None) -> Any:
        return self._base.facts(table) if table is not None else self._base.facts()

    def search(self, text: str, limit: int = 20) -> Any:
        return self._base.search(text, limit)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


def with_timezone(base: Any, root: Path) -> Any:
    try:
        tz = pj.load_doc(root).get("timezone")
    except ServiceError:
        tz = None
    return TzKnowledge(base, tz)


def knowledge_for(root: Path) -> Any:
    from analyst.contracts import KnowledgeMode

    return with_timezone(ks.store(root, KnowledgeMode.CONFIRMED) or _EmptyKnowledge(), root)


def knowledge_for_step(root: Path, doc: dict[str, Any], step: dict[str, Any]) -> Any:
    """Знания проекта и шаги, из которых читает местный шаг (`with_steps`): сумма по count(*) шага-источника — не «не проверено»."""
    base = knowledge_for(root)
    if step.get("source") != "local":
        return base
    from analyst.checks.steps import StepDef, with_steps

    g = graph(root, doc)
    by_id = {x["id"]: x for x in doc["steps"]}
    defs = {}
    for sid in chain_order(g, step["id"]):
        st = by_id.get(sid)
        if st is not None and sid != step["id"] and st.get("kind") == "sql":
            defs[st["name"]] = StepDef(st["name"], sql_of(root, doc["id"], st), st.get("title") or st["name"])
    return with_steps(base, defs) if defs else base


def column_props(knowledge: Any, sql: str) -> dict[str, dict[str, Any]]:
    """`dateStep` и `unitKey` колонок результата: одна функция проверок, своих догадок нет."""
    from analyst.checks import result_column_properties

    try:
        return {name.lower(): props.as_json() for name, props in result_column_properties(sql, knowledge).items()}
    except Exception:  # noqa: BLE001 - не разобралось: полей нет
        return {}


async def run_checker(root: Path, query: Query, result: Any, probe: Any, knowledge: Any = None) -> list[Finding]:
    from analyst.checks import SqlChecker
    from analyst.guard import SqlGuard

    try:
        found = await SqlChecker(SqlGuard()).check(CheckRequest(query, knowledge if knowledge is not None else knowledge_for(root), result, probe))
    except AnalystError:
        raise
    except Exception as exc:  # noqa: BLE001 - сбой проверок не должен выглядеть как «чисто»
        why = T("s_analyses_041", name=type(exc).__name__)
        return [Finding(i, CheckState.NOT_CHECKED, why) for i in STAGE0_CHECKS]
    return list(found)


def _keep(value: Any) -> Any:
    """Текст находки хранится ключом и параметрами, а не готовой строкой: язык выбирается при показе (старые записи со строкой читаются как есть)."""
    from analyst.text import M

    return value.to_json() if isinstance(value, M) else value


def findings_json(findings: list[Finding]) -> list[dict[str, Any]]:
    return [{"id": f.id, "result": f.result.value, "message": _keep(f.message), "fix": _keep(f.fix),
             "evidence": json.loads(json.dumps(dict(f.evidence), default=str, ensure_ascii=False))} for f in findings]


# --- выполнение -----------------------------------------------------------------------------------------------------


def result_path(root: Path, run: dict[str, Any]) -> Path:
    return sv.results_dir(root, run["sourceId"]) / f"{run['executorRef']}.parquet"


async def catalog_table_columns(ex: Any) -> dict[str, list[str]]:
    """Колонки таблиц источника по порядку (для разбора скрытых колонок: звёздочки и сопоставление по месту)."""
    out: dict[str, list[str]] = {}
    for r in await sv.catalog_columns(ex):
        out.setdefault(f"{r['schema_name']}.{r['table_name']}".lower(), []).append(r["column_name"])
        out.setdefault(str(r["table_name"]).lower(), []).append(r["column_name"])
    return out


async def local_executor(ctx: Context, root: Path) -> Any:
    """Исполнитель расчётов по файлам (DuckDB в отдельном процессе). В установленной программе нужна полная изоляция."""
    import os

    from analyst.local.executor import LocalExecutor
    from analyst.local.runtime import IsolationRefused

    cache = ctx.services.setdefault("local_executors", {})
    key = str(root)
    if key not in cache:
        data = Path(os.environ.get("PROVENUM_LOCAL_DATA") or ctx.paths.appdata / "local")
        cache[key] = LocalExecutor(root, data, "local", require_full=os.environ.get("PROVENUM_LOCAL_REQUIRE_FULL", "1") != "0",
                                   on_progress=local_progress(ctx))
    ex = cache[key]
    await start_local(ex)
    from analyst.service import file_svc

    await file_svc.restore(ex, root)  # таблицы файлов проекта подключаются заново после перезапуска
    return ex


def local_progress(ctx: Context) -> Any:
    """Этапы подготовки расчётов (первый запуск, сборка копии Python) идут окну как job.progress идущего задания."""
    def on_progress(stage: str, text: str) -> None:
        if ctx.progress_sinks:
            ctx.progress_sinks[-1](0, None, text)

    return on_progress


async def start_local(ex: Any) -> None:
    """Запуск процесса расчётов. Человеку — одно понятное предложение и что делать, подробности (тексты ошибок, пути) только в журнал службы."""
    from analyst.local.runtime import IsolationRefused
    from analyst.service.rpc import log

    import os

    try:
        flag = os.environ.get("PROVENUM_TEST_LOCAL_FAIL")  # только в тестах: файл-флаг имитирует отказ подготовки места для расчётов
        if flag and Path(flag).exists():
            raise AnalystError(ErrorCode.CONNECTION, "Command ['python'] TimeoutExpired", "")
        await ex.start()
    except IsolationRefused as exc:
        log(f"local start refused: {str(exc)[:300]}")
        raise ServiceError("local_unavailable", T("s_analyses_042"),
                           T("s_analyses_043"), detail="isolation_unavailable") from None
    except AnalystError as exc:
        detail = getattr(exc, "detail", "")
        log(f"local start failed: {detail} {exc.message[:300]}")
        if detail == "local_prepare_timeout":
            raise ServiceError("local_unavailable", T("s_analyses_044"),
                               T("s_analyses_045"), detail="local_prepare_timeout") from None
        if detail == "runtime_no_access":
            raise ServiceError("local_unavailable", T("s_analyses_046"),
                               T("s_analyses_047")) from None
        raise ServiceError("local_unavailable", T("s_analyses_048"),
                           T("s_analyses_049"),
                           detail="prepare_failed") from None
    except Exception as exc:  # noqa: BLE001
        log(f"local start failed: {type(exc).__name__} {str(exc)[:200]}")
        raise ServiceError("local_unavailable", T("s_analyses_050"), T("s_analyses_051")) from None


def isolation_finding(ex: Any) -> dict[str, Any] | None:
    iso = ex.isolation
    if iso.level == "full":
        return None
    return {"id": "isolation", "result": "warning", "evidence": {},
            "message": _keep(T("s_isolation_partial", details="; ".join(iso.details))),
            "fix": _keep(T("s_analyses_053"))}


async def execute_step(ctx: Context, root: Path, pdoc: dict[str, Any], doc: dict[str, Any], step: dict[str, Any],
                       g: dict[str, list[str]], sql_override: str | None = None, *, params_doc: dict[str, Any] | None = None,
                       store: tuple[str, str] | None = None, dep_key: Any = None, rewrite: tuple[str, dict[str, Any], list[Any], str] | None = None) -> dict[str, Any]:
    """Выполняет шаг. `params_doc` — значения параметров вместо параметров анализа (плитка дашборда), `store` — где сохранить запуск."""
    import time

    aid, sid = doc["id"], step["id"]
    out_aid, out_sid = store or (aid, sid)
    sql = sql_override if sql_override is not None else sql_of(root, aid, step)
    fp = fingerprint(root, doc, step, g) if sql_override is None else "selection"  # после изучения таблиц считается ещё раз
    fp0 = fingerprint(root, doc, step, g, False) if sql_override is None else "selection"
    exec_sql = rewrite[0] if rewrite else sql  # с условиями фильтров дашборда: выполняется он, а свойства колонок и скрытие считаются по запросу без условий
    base_sql = rewrite[3] if rewrite else sql  # (при провале — с новым шагом даты)
    run: dict[str, Any] = {"fingerprint": fp, "fp0": fp0, "kv": KV, "sql": exec_sql, "source": step.get("source"), "executedAt": now(), "tz": pdoc.get("timezone") or "UTC",
                           **({"filters": rewrite[2]} if rewrite else {})}
    try:
        if not sql.strip():
            raise ServiceError("bad_request", T("s_analyses_054"), T("s_analyses_055"))
        params = bound_params({**(params_doc if params_doc is not None else doc["params"]), **(rewrite[1] if rewrite else {})}, exec_sql)
        hidden_env: dict[str, set[str]] = {}
        tcols: dict[str, list[str]] = {}
        if step.get("source") == "local":
            ex = await local_executor(ctx, root)
            by_id = {s["id"]: s for s in doc["steps"]}
            for dep_id in g.get(sid, ()):  # результаты зависимых шагов становятся таблицами с именем шага
                dep_run = read_run(root, *(dep_key(dep_id) if dep_key else (aid, dep_id)))
                dep = by_id[dep_id]
                if dep_run is None or dep_run.get("error") or not dep_run.get("ref"):
                    raise ServiceError("bad_request", T("s_analyses_056", name=dep['name']), T("s_analyses_057"))
                await ex.add_table(dep["name"], result_path(root, dep_run), kind="step")
                hidden_env[dep["name"].lower()] = {h.lower() for h in dep_run.get("hidden", [])}
                tcols[dep["name"].lower()] = [c["name"] for c in dep_run["columns"]]
            for fe in sv.entries(pdoc):  # скрытые колонки файлов: «main.таблица.колонка»
                if fe.get("type") == "file" and fe.get("hidden"):
                    for k, v in hidden_mod.env_from_source(fe["hidden"]).items():
                        hidden_env.setdefault(k, set()).update(v)
                if fe.get("type") == "file":
                    tcols.setdefault(fe["table"].lower(), [c["name"] for t in ex.tables() if t.name.lower() == fe["table"].lower() for c in t.columns])
            source_id, source_name = "local", "local"
            limits = Limits()
        else:
            entry = sv.find(pdoc, step["source"])
            ex = await sv.get_executor(ctx, root, pdoc, entry)
            source_id, source_name = entry["id"], entry["name"]
            lim = entry.get("limits") or sv.DEFAULT_LIMITS
            limits = Limits(seconds=float(lim["seconds"]), rows=int(lim["rows"]))
            hidden_env = hidden_mod.env_from_source(entry.get("hidden") or [])
            if hidden_env:
                tcols = await catalog_table_columns(ex)
        query = Query(exec_sql, source_id, Author.USER, params)
        t0 = time.monotonic()
        try:
            result = await ex.run(query, limits)
        except (ValueError, OverflowError) as exc:  # драйвер не смог прочитать значение (дата до нашей эры, год вне 1-9999)
            from analyst.service.rpc import log

            log(f"result value not readable: {type(exc).__name__}")
            raise ServiceError("bad_sql", T("s_analyses_058"),
                               T("s_analyses_059")) from None
        diag.count(rows=int(result.rows))
        # запрос прошёл: теперь изучаются его таблицы, если они встретились впервые (ошибочный запрос изучения не запускает)
        unlearned = await learn_svc.for_sql(ctx, root, source_id, sql)
        if sql_override is None and fp0 == fingerprint(root, doc, step, g, False):
            run["fingerprint"] = fingerprint(root, doc, step, g)
        kn = knowledge_for_step(root, doc, step)
        findings = [*await run_checker(root, query, result, ex, kn), *unlearned]
        positions = hidden_mod.hidden_positions(
            base_sql, hidden_env, len(result.columns), "duckdb" if step.get("source") == "local" else "postgres", tcols)
        run.update(meta_from_result(result, findings, params, positions, source_id, source_name, knowledge=kn, props_sql=base_sql))
        if step.get("source") == "local":
            warn = isolation_finding(ex)
            if warn:
                run["findings"].append(warn)
        else:
            sv.mark_down(ctx, pdoc, source_id, None)
    except ServiceError as err:
        run["error"] = err.to_stored()
    except AnalystError as exc:
        err = from_exception(exc)
        if err.code == "internal" and re.search(r"ValueError|OverflowError", exc.message):  # драйвер не прочитал значение (дата до нашей эры и т. п.)
            err = ServiceError("bad_sql", T("s_analyses_060"),
                               T("s_analyses_061"))
        named = False
        if err.code == "pg_privilege" and step.get("source") not in (None, "local"):
            names = await learn_svc.denied_names(ctx, root, step["source"], sql)  # нет права: называем таблицу, если её можно установить
            if names:
                err, named = sv.no_access_error(names), True
        run["error"] = err.to_stored()
        if err.code.startswith("pg_") and not named and step.get("source") not in (None, "local"):
            sv.mark_down(ctx, pdoc, step["source"], err.message)
    if sql_override is not None:
        run["fingerprint"] = "selection"
    run["analysis"], run["step"] = out_aid, out_sid
    write_json_atomic(runs_path(root, out_aid, out_sid), run)
    if run.get("ref"):
        _index_ref(root, run["ref"], out_aid, out_sid)
    return run


def meta_from_result(result: Any, findings: list[Finding], params: dict[str, Any], positions: set[int], source_id: str, source_name: str,
                     knowledge: Any = None, props_sql: str | None = None) -> dict[str, Any]:
    """Всё, что нужно паспорту и страницам результата: хранится в `.local/runs`."""
    nonfinite = _nonfinite_columns(result)
    props = column_props(knowledge, props_sql or result.query.sql) if knowledge is not None else {}
    return dict(
        ref=f"{source_id}:{result.ref}", executorRef=result.ref, sourceId=source_id, sourceName=source_name,
        columns=[{"name": c.name, "type": "other" if c.name in nonfinite else column_type(c.type), "unit": c.unit, "sql_type": c.type, "hidden": i in positions,
                  **props.get(c.name.lower(), {}), **({"nonFinite": True} if c.name in nonfinite else {})}
                 for i, c in enumerate(result.columns)],
        rows=result.rows, truncated=result.truncated, executedAt=utc_z(result.executed_at), durationMs=result.duration_ms,
        findings=findings_json(findings), params={k: _param_json(v) for k, v in params.items()}, ptypes=_param_types(params),
        hidden=hidden_mod.apply([c.name for c in result.columns], positions), fingerprint_result=result.fingerprint,
    )


def _nonfinite_columns(result: Any) -> set[str]:
    """Колонки с NaN или бесконечностью: числом такая колонка не считается, складывать её нельзя."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    out: set[str] = set()
    try:
        table = pq.read_table(result.path)
    except Exception:  # noqa: BLE001
        return out
    for name in table.column_names:
        col = table.column(name)
        try:
            if pa.types.is_floating(col.type):
                bad = pc.any(pc.or_(pc.is_nan(col), pc.is_inf(col))).as_py()
            elif pa.types.is_string(col.type) and any(c.name == name and column_type(c.type) == "decimal" for c in result.columns):
                bad = pc.any(pc.is_in(col, pa.array(["NaN", "Infinity", "-Infinity"]))).as_py()
            else:
                continue
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
            continue
        if bad:
            out.add(name)
    return out


def save_run(root: Path, aid: str, sid: str, run: dict[str, Any]) -> None:
    run["analysis"], run["step"] = aid, sid
    run.setdefault("tz", pj.load_doc(root).get("timezone") or "UTC")  # пояс запуска: по нему время показывается и выгружается
    write_json_atomic(runs_path(root, aid, sid), run)
    if run.get("ref"):
        _index_ref(root, run["ref"], aid, sid)


def _param_types(params: dict[str, Any]) -> dict[str, str]:
    """Тип значения параметра, который JSON не хранит: по нему значение читается обратно (`params_from_run`)."""
    out: dict[str, str] = {}
    for k, v in params.items():
        if isinstance(v, datetime):
            out[k] = "datetime"
        elif isinstance(v, date):
            out[k] = "date"
        elif isinstance(v, Decimal):
            out[k] = "decimal"
    return out


def params_from_run(run: dict[str, Any]) -> dict[str, Any]:
    """Значения параметров запуска как были при расчёте (период, список, дата, число с дробью)."""
    from analyst.contracts import DateRange

    out: dict[str, Any] = {}
    types = run.get("ptypes") or {}
    for k, v in (run.get("params") or {}).items():
        if isinstance(v, dict) and "start" in v:
            out[k] = DateRange(date.fromisoformat(v["start"]), date.fromisoformat(v["end"]))
        elif isinstance(v, list):
            out[k] = tuple(v)
        elif types.get(k) == "datetime":
            out[k] = datetime.fromisoformat(v)
        elif types.get(k) == "date":
            out[k] = date.fromisoformat(v)
        elif types.get(k) == "decimal":
            out[k] = Decimal(str(v))
        else:
            out[k] = v
    return out


def _param_json(v: Any) -> Any:
    from analyst.contracts import DateRange

    if isinstance(v, DateRange):
        return {"start": v.start.isoformat(), "end": v.end.isoformat()}
    if isinstance(v, tuple):
        return list(v)
    if isinstance(v, date | datetime):
        return v.isoformat()
    return str(v) if isinstance(v, Decimal) else v


def column_type(sql_type: str) -> str:
    t = sql_type.lower()
    if "[]" in t or t.startswith(("_", "list", "array", "struct", "map", "interval", "money")):
        return "other"  # массивы, интервалы и деньги числами не складываются: показываются как есть
    if t.startswith(("int", "smallint", "bigint", "serial", "tinyint", "hugeint", "ubigint", "uinteger")):
        return "integer"
    if t.startswith(("numeric", "decimal", "money")):
        return "decimal"
    if t.startswith(("double", "real", "float")):
        return "float"
    if t == "date":
        return "date"
    if t.startswith("timestamp"):
        return "datetime"
    if t.startswith("bool"):
        return "boolean"
    if t.startswith(("text", "char", "varchar", "uuid", "citext", "string")):
        return "text"
    return "other"


def _index_ref(root: Path, ref: str, aid: str, sid: str) -> None:
    p = root / ".local" / "runs" / "index.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    data[ref] = [aid, sid]
    write_json_atomic(p, data)


def locate(root: Path, ref: str) -> tuple[str, str]:
    p = root / ".local" / "runs" / "index.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    if ref not in data:
        raise ServiceError("not_found", T("s_analyses_062"))
    return data[ref][0], data[ref][1]

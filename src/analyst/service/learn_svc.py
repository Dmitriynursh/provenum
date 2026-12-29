"""Изучение по требованию: таблица изучается, когда она впервые понадобилась запросу анализа, плитке дашборда или агенту, либо по кнопке.

При подключении базы и загрузке файла читается только каталог (названия и типы). Состояние — `.local/learned.json`: какие таблицы изучены,
чего не удалось, и какие таблицы изучались вместе (связь между двумя таблицами ищется, когда они впервые встретились в одном запросе).
Не изучилось — запрос всё равно показывается, но с находкой «не проверено» и причиной; сами повторять не пытаемся, для этого есть кнопка.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from analyst.contracts import CheckState, Column, Finding, KnowledgeMode, Limits, Table
from analyst.knowledge import Discoverer
from analyst.knowledge.discover import STEP_KIND, WHOLE, DiscoverConfig
from analyst.knowledge.model import FORMAT, fact_to_json
from analyst.knowledge.schema import TableSchema, read_schema
from analyst.knowledge.store import KnowledgeStore
from analyst.service import diag
from analyst.service import knowledge_svc as ks
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError, from_exception
from analyst.service.files import write_json_atomic
from analyst.service.i18n import T
from analyst.service.rpc import Context, log
from analyst.service.util import now

LOCAL = "local"
AUTO = {"query": 30.0, "total": 150.0}  # сколько запрос человека может ждать изучения своих таблиц, секунд
MANUAL = {"query": 60.0, "total": 900.0}
CATALOG_TTL = 600.0
CACHE_TTL = 1800.0
_LOST = {"connection", "cancelled"}  # временный обрыв: не запоминается, следующий запрос попробует снова


# --- какие таблицы называет запрос -------------------------------------------------------------------------------


_TABLES_OF: dict[tuple[str, str], frozenset[str] | None] = {}
_WITH_OF: dict[tuple[str, str], frozenset[str]] = {}  # имена из `with` того же запроса: это не таблицы источника


def tables_of(sql: str, dialect: str) -> frozenset[str] | None:
    """Таблицы запроса строчными буквами («схема.имя» или «имя»). None — запрос не разобрался: это не то же, что «таблиц нет»."""
    key = (dialect, sql)
    if key in _TABLES_OF:
        return _TABLES_OF[key]
    import sqlglot
    from sqlglot import exp

    from analyst.service.analyses import PARAM_RE

    found: frozenset[str] | None
    try:
        tree = sqlglot.parse_one(PARAM_RE.sub("(0)", sql), read=dialect)
        found = frozenset((f"{t.db}.{t.name}" if t.db else t.name).lower() for t in tree.find_all(exp.Table) if t.name)
        _WITH_OF[key] = frozenset(c.alias_or_name.lower() for c in tree.find_all(exp.CTE))
    except Exception:  # noqa: BLE001
        found = None
    if len(_TABLES_OF) > 4000:
        _TABLES_OF.clear()
        _WITH_OF.clear()
    _TABLES_OF[key] = found
    return found


def resolve(names: Iterable[str], known: Iterable[str]) -> set[str]:
    """Полные имена среди известных. Имя без схемы: таблица из `public`, если она там есть, иначе все с таким именем."""
    full: dict[str, str] = {}
    bare: dict[str, list[str]] = {}
    for k in known:
        full[k.lower()] = k
        bare.setdefault(k.lower().rsplit(".", 1)[-1], []).append(k)
    out: set[str] = set()
    for n in names:
        n = n.lower()
        if n in full:
            out.add(full[n])
        elif "." not in n:
            same = bare.get(n, [])
            out.update([k for k in same if k.lower().startswith("public.")] or same)
    return out


def _mentions(text: str, tables: Iterable[str]) -> bool:
    return any(re.search(rf"(?<![\w.]){re.escape(t)}(?!\w)", text) for t in tables if t in text)


# --- состояние ----------------------------------------------------------------------------------------------------


def _path(root: Path) -> Path:
    return root / ".local" / "learned.json"


def _auto_tables(root: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for p in (root / "knowledge" / "auto").glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out[d["table"]] = d
        except (OSError, ValueError, KeyError):
            continue
    return out


_STATE: dict[str, tuple[Any, dict[str, Any]]] = {}


def _stamp(root: Path) -> Any:
    out = []
    for p in (_path(root), root / "knowledge" / "auto", root / "knowledge" / "report.json", root / ".local" / "scan.json"):
        try:
            st = p.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def state(root: Path) -> dict[str, Any]:
    """{"tables": {имя: {source, at, state, skipped}}, "groups": [[имя, …], …]}. Проект прежней версии изучался целиком одним проходом:
    его таблицы изучены и знакомы друг с другом, кроме тех, где изучение сорвалось (`report.json`): они изучатся заново при использовании."""
    stamp = _stamp(root)
    hit = _STATE.get(str(root))
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
        st = {"tables": dict(data["tables"]), "groups": [list(g) for g in data["groups"]]}
    except (OSError, ValueError, KeyError, TypeError):
        st = {"tables": {}, "groups": []}
    legacy = {t: d for t, d in _auto_tables(root).items() if t not in st["tables"]}
    if legacy:
        try:
            skipped = json.loads((root / "knowledge" / "report.json").read_text(encoding="utf-8")).get("skipped") or []
        except (OSError, ValueError):
            skipped = []
        broken = {s.get("where") for s in skipped}
        owners = ks._owners(root)  # noqa: SLF001
        try:
            files = _local_ids(pj.load_doc(root))
        except ServiceError:
            files = {LOCAL}
        groups: dict[str | None, list[str]] = {}
        for t, d in legacy.items():
            again = t in broken or WHOLE in broken
            st["tables"][t] = {"source": owners.get(t), "at": d.get("checked_at", ""), "state": "no" if again else "yes", "skipped": []}
            if not again:
                groups.setdefault(LOCAL if owners.get(t) in files else owners.get(t), []).append(t)  # файлы проекта изучались вместе
        st["groups"] += [sorted(g) for g in groups.values()]
    _STATE[str(root)] = (stamp, st)
    return st


def _source_key(root: Path, pdoc: dict[str, Any], source: str) -> str:
    """Файлы проекта для расчётов один источник."""
    return LOCAL if source == LOCAL or any(e["id"] == source and e.get("type") == "file" for e in sv.entries(pdoc)) else source


def _mine(rec: dict[str, Any] | None, key: str, local_ids: set[str]) -> bool:
    if rec is None:
        return False
    owner = rec.get("source")
    return owner is None or (owner in local_ids if key == LOCAL else owner == key)


def _local_ids(pdoc: dict[str, Any]) -> set[str]:
    return {LOCAL, *(e["id"] for e in sv.entries(pdoc) if e.get("type") == "file")}


def _together(groups: list[list[str]], a: str, b: str) -> bool:
    return any(a in g and b in g for g in groups)


def learned_view(root: Path, name: str, key: str, local_ids: set[str], tables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Поля `learned`, `learnedAt`, `skipped` таблицы для окна. `tables` — уже прочитанное состояние (списки на тысячи таблиц)."""
    rec = (tables if tables is not None else state(root)["tables"]).get(name)
    if not _mine(rec, key, local_ids) or rec["state"] == "no":  # type: ignore[index]
        return {"learned": "no"}
    out: dict[str, Any] = {"learned": rec["state"]}  # type: ignore[index]
    if rec.get("at"):  # type: ignore[union-attr]
        out["learnedAt"] = rec["at"]  # type: ignore[index]
    if rec["state"] == "partial":  # type: ignore[index]
        out["skipped"] = _reasons(rec)  # type: ignore[arg-type]
    return out


def _reasons(rec: dict[str, Any]) -> list[str]:
    out = []
    for s in rec.get("skipped") or []:
        why = s.get("code") if s.get("code") in ("timeout", "permission") else "other"
        out.append(str(T("s_learn_skip", step=str(T(f"s_learn_step_{STEP_KIND.get(s.get('step'), 'other')}")), why=str(T(f"s_learn_why_{why}")))))
    return list(dict.fromkeys(out)) or [str(T("s_learn_skip", step=str(T("s_learn_step_profile")), why=str(T("s_learn_why_other"))))]


def learned_tables(root: Path, pdoc: dict[str, Any], source: str) -> list[str]:
    """Уже изученные (хотя бы частично) таблицы одного источника; у файла — только его таблица."""
    key, local_ids = _source_key(root, pdoc, source), _local_ids(pdoc)
    own = {f"main.{e['table']}" for e in sv.entries(pdoc) if e["id"] == source and e.get("type") == "file"}
    return sorted(t for t, r in state(root)["tables"].items() if _mine(r, key, local_ids) and r["state"] != "no" and (not own or t in own))


def mark_changed(root: Path, tables: set[str]) -> None:
    """Содержимое таблиц сменилось (файл заменён): при следующем использовании они изучаются заново, до этого прежние знания видны."""
    st = state(root)
    new = {"tables": {t: ({**r, "state": "no", "skipped": []} if t in tables else r) for t, r in st["tables"].items()},
           "groups": _without(st["groups"], tables)}
    write_json_atomic(_path(root), new)
    _STATE.pop(str(root), None)


def account_changed(ctx: Context, root: Path, pdoc: dict[str, Any], source: str) -> None:
    """К базе подключаются другой ролью: права читаются заново, а изученные таблицы изучатся снова при следующем использовании."""
    ctx.services.get("catalogs", {}).pop((str(root), source), None)
    ctx.services.get("rights_checked", {}).pop((str(root), source), None)
    mark_changed(root, set(learned_tables(root, pdoc, source)))


def visibility_changed(ctx: Context, root: Path, key: str, was: Iterable[str], hidden: Iterable[str]) -> None:
    """Человек скрыл или открыл колонки. Знания о скрытых уходят с диска сразу, не дожидаясь нового изучения; у открытых знаний нет,
    поэтому их таблица изучится заново, когда понадобится."""
    old, new = {h.lower() for h in was}, {h.lower() for h in hidden}
    st, owners = state(root), ks._owners(root)  # noqa: SLF001
    mine = {t for t in _auto_tables(root) if owners.get(t) in (key, None)}
    opened = {t for t in st["tables"] if t in mine and any(h.startswith(t.lower() + ".") for h in old - new)}
    if new - old:
        trusted = pj.trust_store(ctx).is_trusted(root)
        if ks.scrub_hidden(root, mine, new):
            pj.trust_store(ctx).refresh_if(root, trusted)
    if opened:
        mark_changed(root, opened)


def forget(root: Path, tables: set[str]) -> None:
    st = state(root)
    write_json_atomic(_path(root), {"tables": {t: r for t, r in st["tables"].items() if t not in tables}, "groups": _without(st["groups"], tables)})
    _STATE.pop(str(root), None)
    ks.forget_tables(root, tables)


def _without(groups: list[list[str]], tables: set[str]) -> list[list[str]]:
    return [g2 for g in groups if len(g2 := [t for t in g if t not in tables]) > 1]


# --- источник: исполнитель и каталог ------------------------------------------------------------------------------


async def _probe(ctx: Context, root: Path, pdoc: dict[str, Any], key: str) -> Any:
    if key == LOCAL:
        from analyst.knowledge.local import LocalProbe
        from analyst.service import analyses as an

        return LocalProbe(await an.local_executor(ctx, root))
    return await sv.get_executor(ctx, root, pdoc, sv.find(pdoc, key))


async def catalog(ctx: Context, root: Path, pdoc: dict[str, Any], source: str, *, fresh: bool = False, whole: bool = False) -> dict[str, TableSchema]:
    """Таблицы источника с колонками, без чтения данных. У базы ответ каталога помнится десять минут. `whole` — и невыбранные при подключении."""
    key = _source_key(root, pdoc, source)
    ex = await _probe(ctx, root, pdoc, key)
    if key == LOCAL:
        files = {f"main.{e['table']}".lower() for e in sv.entries(pdoc) if e.get("type") == "file"}
        return {n: t for n, t in (await ex.schema()).items() if n.lower() in files}  # результаты шагов — не таблицы источника
    kept = ctx.services.setdefault("catalogs", {})
    hit = kept.get((str(root), key))
    if hit is None or fresh or hit[2] is not ex or time.monotonic() - hit[0] > CATALOG_TTL:  # подключение сменилось — каталог читается снова
        hit = kept[(str(root), key)] = (time.monotonic(), await read_schema(ex), ex)
    chosen = set() if whole else set(sv.find(pdoc, key).get("tables") or ())
    return {n: t for n, t in hit[1].items() if not chosen or n in chosen}


# --- изучение -----------------------------------------------------------------------------------------------------


_RETRY_CODES = {"permission", "no_access", "connection"}  # помеха снаружи: её могли убрать, пока программа была закрыта


def _retry(ctx: Context, root: Path) -> set[str]:
    """Таблицы, которые в этом запуске программы уже пробовали изучить повторно: второй раз без кнопки не пробуем."""
    return ctx.services.setdefault("learn_retried", {}).setdefault(str(root), set())


def _todo(root: Path, want: set[str], cat: dict[str, TableSchema], key: str, local_ids: set[str], tried: set[str] = frozenset()) -> tuple[set[str], bool]:  # type: ignore[assignment]
    """Какие таблицы изучать заново и есть ли пара, которая ещё не встречалась в одном запросе. Таблица, изученная не полностью из-за прав
    или связи, изучается ещё раз при первом же обращении после запуска программы: права могли выдать."""
    st = state(root)
    auto = _auto_tables(root)
    fresh = set()
    for t in want:
        rec = st["tables"].get(t)
        if not _mine(rec, key, local_ids) or rec["state"] == "no" or (t in auto and auto[t].get("fingerprint") != cat[t].fingerprint):  # type: ignore[index]
            fresh.add(t)
        elif t not in tried and rec["state"] == "partial" and any(s.get("code") in _RETRY_CODES for s in rec.get("skipped") or ()):  # type: ignore[index]
            fresh.add(t)
    names = sorted(want)
    pairs = any(not _together(st["groups"], a, b) for i, a in enumerate(names) for b in names[i + 1 :])
    return fresh, pairs


def _lock(ctx: Context, root: Path, key: str) -> asyncio.Lock:
    return ctx.services.setdefault("learn_locks", {}).setdefault((str(root), key), asyncio.Lock())


def drop_cache(ctx: Context, root: Path, key: str) -> None:
    ctx.services.setdefault("learn_cache", {}).pop((str(root), key), None)


RECHECK_SECONDS = 30.0  # как часто изучение заново читает права, пока каталог показывает таблицу без права


async def _without_blocked(ctx: Context, root: Path, pdoc: dict[str, Any], key: str, cat: dict[str, TableSchema], want: set[str], manual: bool,
                           say: Any) -> tuple[dict[str, TableSchema], set[str]]:
    """Таблицы без права читать не изучаются и к базе не обращаются. Право могли выдать после чтения каталога: тогда каталог читается заново
    (по кнопке всегда, при запросе не чаще раза в полминуты). Не осталось ни одной читаемой — отказ с названием таблицы."""
    blocked = {n for n in want if not cat[n].readable}
    if not blocked:
        return cat, want
    again = ctx.services.setdefault("rights_checked", {})
    last = again.get((str(root), key), 0.0)
    if manual or time.monotonic() - last > RECHECK_SECONDS:
        again[(str(root), key)] = time.monotonic()
        cat = await catalog(ctx, root, pdoc, key, fresh=True)
        want = resolve(want, cat)
        blocked = {n for n in want if not cat[n].readable}
    if not blocked:
        return cat, want
    if not want - blocked:
        raise sv.no_access_error(blocked)
    if say is not None:
        say(T("s_nr_skipped", tables=sv.names_text(blocked)))
    return cat, want - blocked


async def denied_names(ctx: Context, root: Path, source: str, sql: str) -> list[str]:
    """Какие таблицы запроса роль не может читать: каталог читается заново, права могли смениться. Не удалось узнать — пусто."""
    try:
        pdoc = pj.load_doc(root)
        key = _source_key(root, pdoc, source)
        if key == LOCAL:
            return []
        cat = await catalog(ctx, root, pdoc, key, fresh=True)
        return sorted(n for n in resolve(tables_of(sql, "postgres") or (), cat) if not cat[n].readable)
    except Exception:  # noqa: BLE001
        return []


async def learn(ctx: Context, root: Path, source: str, names: Iterable[str], say: Any = None, *, manual: bool = False) -> set[str]:
    """Изучает названные таблицы, если они ещё не изучены (по кнопке — всегда), и связи между ними. Возвращает полные имена.
    Сбой источника поднимается наверх; что не удалось по существу (не уложилось во время, нет прав), записывается в состояние."""
    pdoc = pj.load_doc(root)
    key = _source_key(root, pdoc, source)
    local_ids = _local_ids(pdoc)
    names = {n.lower() for n in names}
    cat = await catalog(ctx, root, pdoc, key)
    want = resolve(names, cat)
    if key != LOCAL and len(want) < len(names) and not manual and any(not resolve([n], cat) and "." in n for n in names):
        cat = await catalog(ctx, root, pdoc, key, fresh=True)  # таблицу могли создать только что
        want = resolve(names, cat)
    if key != LOCAL:
        cat, want = await _without_blocked(ctx, root, pdoc, key, cat, want, manual, say)
    tried = _retry(ctx, root)
    if not want or (not manual and not any(_todo(root, want, cat, key, local_ids, tried))):
        return want
    lock = _lock(ctx, root, key)
    async with lock:
        fresh, pairs = _todo(root, want, cat, key, local_ids, tried)  # пока ждали, эти таблицы мог изучить другой запрос
        if manual:
            fresh = set(want)
            drop_cache(ctx, root, key)
        if not fresh and not pairs:
            return want
        tried |= fresh
        diag.count(tables=len(want))
        scanning: set[str] = ctx.services.setdefault("scanning", set())
        owner_ids = {key} if key != LOCAL else {e["id"] for e in sv.entries(pdoc) if e.get("type") == "file" and f"main.{e['table']}" in want}
        scanning |= owner_ids
        ctx.emit({"type": "project.changed", "project": str(root)})
        try:
            learned = await _discover(ctx, root, pdoc, key, want, fresh, say, MANUAL if manual else AUTO)
            _write(ctx, root, pdoc, key, learned, fresh, cat)
        finally:
            scanning -= owner_ids
            ctx.emit({"type": "project.changed", "project": str(root)})
        for sid in sorted(owner_ids):
            ctx.emit({"type": "knowledge.changed", "project": str(root), "source": sid})
    return want


async def _discover(ctx: Context, root: Path, pdoc: dict[str, Any], key: str, want: set[str], fresh: set[str], say: Any, limits: dict[str, float]) -> Any:
    caches = ctx.services.setdefault("learn_cache", {})
    born, cache = caches.get((str(root), key), (0.0, None))
    if cache is None or time.monotonic() - born > CACHE_TTL:
        cache = {}
        caches[(str(root), key)] = (time.monotonic(), cache)
    probe = await _probe(ctx, root, pdoc, key)
    cfg = DiscoverConfig(timezone=pdoc.get("timezone"), tables=tuple(sorted(want)), total_seconds=limits["total"],
                         limits=Limits(seconds=limits["query"], rows=100_000))
    d = Discoverer(probe, key, cfg, None, cache)
    task = asyncio.ensure_future(d.learn())
    try:
        while not task.done():
            if say is not None and d.now:
                name = d.now.removeprefix("main.") if key == LOCAL else d.now
                say(T("s_learn_first" if d.now in fresh else "s_learn_links", table=name))
            await asyncio.wait({task}, timeout=0.3)
    except asyncio.CancelledError:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    finally:
        purge = getattr(getattr(probe, "_ex", None) if key == LOCAL else probe, "purge_service", None)
        if purge is not None:
            purge()
    learned = task.result()
    lost = next((s for s in learned.report.get("skipped") or [] if s.get("code") in _LOST), None)
    if lost is not None:
        from analyst.contracts import AnalystError, ErrorCode

        raise AnalystError(ErrorCode.CONNECTION, lost.get("message") or str(T("s_learn_lost")), str(T("s_learn_lost_fix")), retryable=True)
    return learned


def _write(ctx: Context, root: Path, pdoc: dict[str, Any], key: str, learned: Any, fresh: set[str], cat: dict[str, TableSchema]) -> None:
    """Дописывает изученное к прежним знаниям.

    Таблица изучена впервые или заново — её знания заменяются (кроме знаний о связях с таблицами, которых в этот раз не было). Таблица уже
    была изучена, а сейчас встретилась с новой — к её знаниям только добавляются связи с соседями: остальное не трогается, иначе
    результаты, посчитанные по ней раньше, без причины стали бы устаревшими."""
    from analyst.service import analyses as an

    an.adopt_legacy_runs(root)
    was = pj.trust_store(ctx).is_trusted(root)
    # скрыть колонку могли, пока шло изучение: берём нынешний список, а не тот, с которого начали
    hidden = {h for e in sv.entries(pj.load_doc(root)) if (e["id"] == key or (key == LOCAL and e.get("type") == "file")) for h in e.get("hidden") or ()}
    ks.drop_hidden(learned, hidden)
    st = state(root)
    auto = _auto_tables(root)
    here = set(learned.tables)
    outside = (set(auto) | set(st["tables"])) - here
    failed = set(learned.report.get("not_learned") or ())
    adir = root / "knowledge" / "auto"
    adir.mkdir(parents=True, exist_ok=True)
    kept_ids: set[str] = set()
    added_ids: set[str] = set()
    changed = {t for t in here if t in auto and auto[t].get("fingerprint") != cat[t].fingerprint}
    for name, out in learned.tables.items():
        if name in failed:
            continue
        mates = here - {name}
        new = [fact_to_json(f) for f in out.facts]
        old = list((auto.get(name) or {}).get("facts") or [])

        def crosses(f: dict[str, Any], others: set[str]) -> bool:
            return _mentions(json.dumps(f.get("data") or {}, ensure_ascii=False), others)

        if name in fresh or name not in auto:
            ids = {f["id"] for f in new}
            facts = new + [f for f in old if f["id"] not in ids and name not in changed and crosses(f, outside)]
            added_ids |= ids
            t = out.schema
            payload = {"format": FORMAT, "table": name, "kind": t.kind, "comment": t.comment, "rows_estimate": t.rows_estimate, "fingerprint": t.fingerprint,
                       "checked_at": out.checked_at,
                       "columns": [{"name": c.name, "type": c.type, "nullable": c.nullable, "comment": c.comment} for c in t.columns]}
        else:
            ids = {f["id"] for f in old}
            more = [f for f in new if crosses(f, mates) or (f["id"] not in ids and f.get("kind") not in ("table", "grain", "key", "date"))]
            more_ids = {f["id"] for f in more}
            facts = [f for f in old if f["id"] not in more_ids] + more
            added_ids |= more_ids
            payload = {k: v for k, v in auto[name].items() if k != "facts"}
        kept_ids |= {f["id"] for f in facts}
        write_json_atomic(adir / f"{name}.json", {**payload, "facts": facts})
    _write_questions(root, learned, fresh - failed, here, outside, kept_ids, added_ids)
    write_json_atomic(root / "knowledge" / "report.json", json.loads(json.dumps(learned.report, ensure_ascii=False, default=str)))
    _write_until(root, learned)
    if not (root / "knowledge" / "human.toml").is_file():
        KnowledgeStore(root)._append_human("")  # noqa: SLF001 - создаёт шаблон для правок человека
    by_file = {f"main.{e['table']}".lower(): e["id"] for e in sv.entries(pdoc) if e.get("type") == "file"}
    owner = {t: (by_file.get(t.lower(), LOCAL) if key == LOCAL else key) for t in here}
    write_json_atomic(root / ".local" / "scan.json", {**ks._owners(root), **{t: owner[t] for t in here - failed}})  # noqa: SLF001
    tables = dict(st["tables"])
    skipped = learned.report.get("skipped") or []
    for t in here:
        mine = [{"step": s.get("step"), "code": s.get("code")} for s in skipped if s.get("where") in (t, WHOLE)]
        before = tables.get(t)
        if t in fresh or before is None:
            tables[t] = {"source": owner[t], "at": now(), "state": "partial" if mine or t in failed else "yes", "skipped": mine}
        elif mine:
            tables[t] = {**before, "state": "partial", "skipped": [*(before.get("skipped") or []), *(m for m in mine if m not in (before.get("skipped") or []))]}
    groups = _without(st["groups"], fresh | changed)
    if len(here) > 1:
        groups = [g for g in groups if not set(g) <= here] + [sorted(here)]
    write_json_atomic(_path(root), {"tables": tables, "groups": groups})
    _STATE.pop(str(root), None)
    pj.trust_store(ctx).refresh_if(root, was)


def _write_questions(root: Path, learned: Any, fresh: set[str], here: set[str], outside: set[str], kept_ids: set[str], added_ids: set[str]) -> None:
    path = root / "knowledge" / "questions.json"
    try:
        old = json.loads(path.read_text(encoding="utf-8"))["questions"]
    except (OSError, ValueError, KeyError):
        old = []
    new = []
    for q in (x.to_json() for x in learned.questions):
        facts = set(q.get("facts") or ())
        # вопрос о таблице, изученной раньше, нужен только если он о новых знаниях или о соседях по запросу
        if q.get("table") in fresh or (facts & added_ids if facts else _mentions(json.dumps(q, ensure_ascii=False), here - {q.get("table")})):
            new.append(q)
    ids = {q["id"] for q in new}
    kept = [q for q in old if q["id"] not in ids and (q.get("table") not in fresh or _mentions(json.dumps(q, ensure_ascii=False), outside))
            and (q.get("table") not in here or not q.get("facts") or set(q["facts"]) <= kept_ids)]
    write_json_atomic(path, {"format": FORMAT, "questions": kept + new})


def _write_until(root: Path, learned: Any) -> None:
    path = root / ".local" / "data_until.json"
    try:
        old = dict(json.loads(path.read_text(encoding="utf-8")).get("tables", {}))
    except (OSError, ValueError):
        old = {}
    write_json_atomic(path, {"format": FORMAT, "tables": {**old, **learned.date_max}})


# --- для запроса: изучить, если нужно, и сказать, чего не хватает -------------------------------------------------


def _say(ctx: Context) -> Any:
    def say(text: Any) -> None:
        if ctx.progress_sinks:
            ctx.progress_sinks[-1](0, None, text)

    return say


async def for_names(ctx: Context, root: Path, source: str, names: Iterable[str], say: Any = None) -> list[Finding]:
    """Готовит знания о таблицах запроса. Сбой изучения не отнимает у человека результат: вместо него находка «не проверено»."""
    names = set(names)
    if not names:
        return []
    want: set[str] | None = None
    blocked: set[str] = set()
    try:
        pdoc = pj.load_doc(root)
        cat = await catalog(ctx, root, pdoc, source)
        want = resolve(names, cat)
        blocked = {n for n in want if not cat[n].readable}
        try:
            want = await learn(ctx, root, source, names, say or _say(ctx))
        except ServiceError as err:
            if err.code != "no_access" or not blocked:
                raise
            want = set()  # читать нечего: остаётся находка с названием таблицы
        blocked = {n for n in blocked if n not in want}
    except Exception as exc:  # noqa: BLE001
        log(f"learning on demand failed: {from_exception(exc).code} {type(exc).__name__}")
    found = _finding(root, source, names if want is None else want)
    if blocked:
        found.append(Finding("learning", CheckState.NOT_CHECKED, T("s_nr_finding", tables=sv.names_text(blocked)), T("s_nr_fix")))
    return found


async def for_sql(ctx: Context, root: Path, source: str, sql: str, say: Any = None) -> list[Finding]:
    return await for_names(ctx, root, source, tables_of(sql, dialect_of(root, source)) or (), say)


def dialect_of(root: Path, source: str) -> str:
    return "duckdb" if _source_key(root, pj.load_doc(root), source) == LOCAL else "postgres"


def _finding(root: Path, source: str, want: Iterable[str], pending: bool = False) -> list[Finding]:
    """Находка «не проверено», если таблицы изучены не полностью."""
    pdoc = pj.load_doc(root)
    key, local_ids, st = _source_key(root, pdoc, source), _local_ids(pdoc), state(root)["tables"]
    bad = sorted(t for t in want if not _mine(st.get(t), key, local_ids) or st[t]["state"] == "no" or (st[t]["state"] != "yes" and not pending))
    if not bad:
        return []
    shown = ", ".join(b.removeprefix("main.") for b in bad[:5])
    return [Finding("learning", CheckState.NOT_CHECKED, T("s_learn_pending" if pending else "s_learn_gap", tables=shown),
                    T("s_learn_pending_fix" if pending else "s_learn_gap_fix"))]


def pending(ctx: Context, root: Path, source: str, sql: str) -> list[Finding]:
    """Для проверки запроса до запуска: какие таблицы изучатся при запуске. К источнику не обращается: каталог берётся уже прочитанный,
    а если его в этом сеансе ещё не читали, имена берутся из самого запроса."""
    pdoc = pj.load_doc(root)
    key = _source_key(root, pdoc, source)
    if key == LOCAL:
        known = [f"main.{e['table']}" for e in sv.entries(pdoc) if e.get("type") == "file"]
    else:
        hit = ctx.services.get("catalogs", {}).get((str(root), key))
        chosen = set(sv.find(pdoc, key).get("tables") or ())
        known = [n for n in (hit[1] if hit else state(root)["tables"]) if not chosen or n in chosen]
        if hit is None:
            dialect = dialect_of(root, source)
            names = tables_of(sql, dialect) or frozenset()
            alien = {n for n in names - _WITH_OF.get((dialect, sql), frozenset()) if not resolve([n], known) and not n.startswith(("pg_", "information_schema."))}
            return _finding(root, source, resolve(names, known) | alien, pending=True)
    return _finding(root, source, resolve(tables_of(sql, dialect_of(root, source)) or (), known), pending=True)


# --- знания для агента и предпросмотра ----------------------------------------------------------------------------


class LiveKnowledge:
    """Все таблицы источника из каталога, а знания только о тех, что уже изучены. После изучения по ходу работы (`refresh`) видит новое."""

    def __init__(self, root: Path, key: str, cat: dict[str, TableSchema], local_ids: set[str]) -> None:
        self._root, self._key, self._cat, self._local = root, key, cat, local_ids
        self.refresh()

    def refresh(self) -> None:
        self._store = ks.store(self._root, KnowledgeMode.CONFIRMED)
        st = state(self._root)["tables"]
        known = {t.name: t for t in self._store.tables()} if self._store is not None else {}
        self._learned = {n for n in known if n in self._cat and _mine(st.get(n), self._key, self._local)}
        self._tables = tuple(
            known[n] if n in self._learned and known[n].fingerprint == t.fingerprint
            else Table(n, tuple(Column(c.name, c.type, None, c.nullable) for c in t.columns), t.comment, t.rows_estimate, t.fingerprint, t.readable)
            for n, t in self._cat.items()
        )
        self._tables = tuple(x if x.readable == self._cat[x.name].readable else dataclasses.replace(x, readable=self._cat[x.name].readable) for x in self._tables)

    def tables(self) -> tuple[Table, ...]:
        return self._tables

    def facts(self, table: str | None = None) -> tuple[Any, ...]:
        if self._store is None:
            return ()
        return tuple(f for f in self._store.facts(table) if f.table in self._learned)

    def questions(self) -> tuple[Any, ...]:
        return tuple(q for q in self._store.questions() if q.table in self._learned) if self._store is not None else ()

    def search(self, text: str, limit: int = 20) -> tuple[Any, ...]:
        found = [x for x in self._store.search(text, 200) if (getattr(x, "table", None) or x.name) in self._learned] if self._store is not None else []
        words = [w for w in re.split(r"\W+", text.lower()) if w]
        scored = []
        for t in self._tables:
            if t.name in self._learned:
                continue
            hay = (t.name + " " + " ".join(c.name for c in t.columns) + " " + t.comment).lower()
            score = sum(2 if w in t.name.lower() else 1 for w in words if w in hay)
            if score:
                scored.append((-score, t.name, t))
        rest = [t for _, _, t in sorted(scored, key=lambda x: x[:2])]
        room = max(limit - len(found), min(len(rest), limit // 2))  # не изученные таблицы не теряются за знаниями об изученных
        return tuple([*found[: limit - min(room, len(rest))], *rest[:room]])

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or self.__dict__.get("_store") is None:
            raise AttributeError(name)
        return getattr(self._store, name)

"""Защита запросов: один оператор, только чтение, список функций. Не разобралось — DENY."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import postgast

from analyst.guard.deepparse import deep_recursion, parse_sql

from analyst.contracts import Author, GuardDecision, Query, Verdict
from analyst.guard.functions import (
    ALLOWED_FUNCTIONS,
    ALLOWED_OPERATORS,
    AGENT_SYSTEM_TABLES,
    FORBIDDEN_RELATIONS,
    is_forbidden_function,
    normalize_function,
)
from analyst.guard.params import BindError, bind

MAX_SQL_CHARS = 500_000

# Узлы дерева разбора, которые встречаются в обычном SELECT. Всё, чего здесь нет, — отказ:
# так новый или редкий вид оператора не проходит «по незнанию».
_ALLOWED_NODES = frozenset(
    """
    SelectStmt RangeVar JoinExpr ColumnRef A_Const A_Expr FuncCall TypeCast TypeName SubLink BoolExpr NullTest
    BooleanTest CaseExpr CaseWhen CoalesceExpr MinMaxExpr ResTarget SortBy WithClause CommonTableExpr
    RangeSubselect RangeFunction WindowDef A_Star String Integer Float Boolean BitString A_ArrayExpr
    A_Indirection A_Indices ParamRef RowExpr SQLValueFunction Alias NamedArgExpr GroupingSet GroupingFunc
    CollateClause List Node ColumnDef JsonIsPredicate JsonFormat
    """.split()
)


@dataclass(frozen=True, slots=True)
class _Problem:
    verdict: Verdict
    code: str
    message: str
    fix: str = ""


@dataclass(slots=True)
class _Scan:
    tables: dict[str, None] = field(default_factory=dict)  # ключ — полное имя (порядок сохраняется)
    bare_tables: list[tuple[str | None, str]] = field(default_factory=list)  # (схема или None, имя)
    functions: dict[str, None] = field(default_factory=dict)  # "имя" или "схема.имя"
    operators: dict[str, None] = field(default_factory=dict)
    problems: list[_Problem] = field(default_factory=list)
    nparams: int = 0
    risky: frozenset[str] = frozenset()  # пользовательские типы с функциями (см. SqlGuard)
    only_refs: set[tuple[str | None, str]] = field(default_factory=set)  # таблицы, названные с ONLY
    inh_refs: set[tuple[str | None, str]] = field(default_factory=set)  # и названные без ONLY
    agent_system_only: bool = False  # автор AGENT: системный каталог только из короткого списка

    def deny(self, code: str, message: str, fix: str = "") -> None:
        self.problems.append(_Problem(Verdict.DENY, code, message, fix))

    def ask(self, code: str, message: str, fix: str = "") -> None:
        self.problems.append(_Problem(Verdict.ASK, code, message, fix))


class SqlGuard:
    """Защита для PostgreSQL.

    ``extra_functions`` — функции, которые человек разрешил для этого подключения (Б-10).
    ``views`` — определения представлений ``{"схема.имя": "SELECT ..."}``: функции внутри них проверяются так же,
    как в самом запросе. Их загружает ``Executor`` из ``pg_views``; без них представления считаются таблицами.
    """

    def __init__(
        self,
        extra_functions: Iterable[str] = (),
        *,
        default_schema: str = "public",
        views: Mapping[str, str] | None = None,
        user_functions: Iterable[str] = (),
        user_operators: Iterable[str] = (),
        risky_types: Iterable[str] = (),
        table_notes: Mapping[str, tuple[str, str, str]] | None = None,
        policies: Mapping[str, Iterable[str]] | None = None,
        extension_functions: Iterable[str] = (),
    ) -> None:
        self._extra = frozenset(f.lower() for f in extra_functions)
        # функции проверенных расширений (на C, не SECURITY DEFINER, владелец расширения — суперпользователь), по pg_depend
        self._ext_functions = frozenset(f.lower() for f in extension_functions)
        self._allowed = ALLOWED_FUNCTIONS | self._extra | self._ext_functions
        self._default_schema = default_schema
        # Имена функций и знаки операторов, которые есть и в пользовательских схемах. Выбор функции идёт по типам
        # аргументов, а не по схеме: public.round(text) подхватит round(колонка_text) вместо pg_catalog.round.
        self._user_functions = frozenset(f.lower() for f in user_functions)
        self._user_operators = frozenset(user_operators)
        # Пользовательские типы, чьи функции запускаются при вводе или приведении (домен с проверкой, тип с
        # приведением через функцию, базовый тип): имена без схемы, нижний регистр.
        self._risky_types = frozenset(t.lower() for t in risky_types)
        # Примечания к таблицам: полное имя -> (вердикт 'ask'|'deny', код, текст). Внешние таблицы, колонки
        # пользовательских типов. Строка вида «таблица» без схемы ищется по имени среди всех схем (строже).
        self._notes = {k.lower(): v for k, v in (table_notes or {}).items()}
        self._notes_bare: dict[str, list[tuple[str, str, str]]] = {}
        for full, note in self._notes.items():
            self._notes_bare.setdefault(full.rpartition(".")[2], []).append(note)
        self._view_defs = dict(views or {})
        self._policy_defs = {k: tuple(v) for k, v in (policies or {}).items()}
        self._views: dict[str, _ViewInfo] = {}
        for name, definition in self._view_defs.items():
            self._views[name] = self._analyze_view(definition)
        # политика строк — как скрытое представление: её выражение выполняется при каждом чтении таблицы
        self._policies: dict[str, list[_ViewInfo]] = {
            tbl: [self._analyze_view(f"SELECT {e}") for e in exprs] for tbl, exprs in self._policy_defs.items()
        }
        self._by_bare: dict[str, list[str]] = {}
        for full in {*self._views, *self._policies, *self._notes}:
            self._by_bare.setdefault(full.rpartition(".")[2], []).append(full)

    def _copy(self, **kw: Any) -> SqlGuard:
        args: dict[str, Any] = {
            "default_schema": self._default_schema,
            "views": self._view_defs,
            "user_functions": self._user_functions,
            "user_operators": self._user_operators,
            "risky_types": self._risky_types,
            "table_notes": self._notes,
            "policies": self._policy_defs,
            "extension_functions": self._ext_functions,
        }
        extra = kw.pop("extra_functions", self._extra)
        args.update(kw)
        return SqlGuard(extra, **args)

    # --- публичное ---------------------------------------------------------------

    def with_catalog(
        self,
        views: Mapping[str, str],
        default_schema: str | None = None,
        *,
        user_functions: Iterable[str] = (),
        user_operators: Iterable[str] = (),
        risky_types: Iterable[str] = (),
        table_notes: Mapping[str, tuple[str, str, str]] | None = None,
        policies: Mapping[str, Iterable[str]] | None = None,
        extension_functions: Iterable[str] = (),
    ) -> SqlGuard:
        """Новая защита с каталогом: представления, функции, операторы, типы, политики строк, внешние таблицы."""
        return self._copy(
            views=views,
            default_schema=default_schema or self._default_schema,
            user_functions=user_functions,
            user_operators=user_operators,
            risky_types=risky_types,
            table_notes=table_notes,
            policies=policies,
            extension_functions=extension_functions,
        )

    def allow_function(self, name: str) -> SqlGuard:
        """Новая защита с ещё одной функцией, которую разрешил человек."""
        return self._copy(extra_functions=self._extra | {name.lower()})

    def decide(self, query: Query) -> GuardDecision:
        try:
            with deep_recursion():
                return self._decide(query)
        except RecursionError:
            return _deny("too_deep", "Запрос слишком глубоко вложен.", "Упростите запрос.")
        except Exception as e:  # сомнение — отказ, а не падение
            return _deny("guard_error", f"Защита не смогла разобрать запрос ({type(e).__name__}).", "Перепишите запрос проще.")

    # --- разбор ------------------------------------------------------------------

    def touched_relations(self, query: Query) -> tuple[tuple[str | None, str], ...]:
        """Все таблицы и представления, которых коснётся запрос, включая вложенные представления и таблицы из политик
        строк: (схема или None, имя). Нужны, чтобы взять на них блокировку до чтения каталога."""
        try:
            with deep_recursion():
                res = self._scan_query(query)
                if isinstance(res, GuardDecision):
                    return ()
                return tuple(self._view_closure(res)[3])
        except Exception:  # noqa: BLE001
            return ()

    def _scan_query(self, query: Query) -> _Scan | GuardDecision:
        sql = query.sql
        if not isinstance(sql, str) or not sql.strip():
            return _deny("empty", "Пустой запрос.", "Напишите SELECT.")
        if len(sql) > MAX_SQL_CHARS:
            return _deny("too_long", "Запрос слишком длинный.", "Сократите запрос.")
        if "\x00" in sql:
            return _deny("parse_error", "В запросе нулевой символ.", "Уберите его.")
        try:
            bound = bind(sql, query.params)
        except BindError as e:
            return _deny(e.code, e.message, e.fix)
        try:
            tree = parse_sql(bound.text)
        except Exception as e:  # PgQueryError, ValueError и прочее
            return _deny("parse_error", f"Запрос не разобран: {_short(e)}", "Исправьте синтаксис.")
        stmts = list(tree.stmts)
        if not stmts:
            return _deny("empty", "В запросе нет оператора.", "Напишите SELECT.")
        if len(stmts) > 1:
            return _deny("multi_statement", "В запросе несколько операторов.", "Отправьте один SELECT без «;» посередине.")
        stmt = stmts[0].stmt
        kind = stmt.WhichOneof("node")
        if kind != "select_stmt":
            return _deny(
                "not_select",
                f"Разрешён только SELECT, а здесь {_STATEMENT_NAMES.get(kind, kind)}.",
                "Перепишите как SELECT или попросите человека выполнить это самому.",
            )
        scan = _Scan(nparams=len(bound.args), risky=self._risky_types, agent_system_only=query.author is Author.AGENT)
        _visit(stmt.select_stmt, scan, frozenset(), self._default_schema)
        return scan

    def _decide(self, query: Query) -> GuardDecision:
        res = self._scan_query(query)
        return res if isinstance(res, GuardDecision) else self._classify(res)

    def _analyze_view(self, definition: str) -> _ViewInfo:
        with deep_recursion():
            return self._analyze_view_inner(definition)

    def _analyze_view_inner(self, definition: str) -> _ViewInfo:
        try:
            tree = parse_sql(definition)
            stmts = list(tree.stmts)
            if len(stmts) != 1 or stmts[0].stmt.WhichOneof("node") != "select_stmt":
                return _ViewInfo(problem="не SELECT")
            scan = _Scan(nparams=0, risky=self._risky_types)
            _visit(stmts[0].stmt.select_stmt, scan, frozenset(), self._default_schema)
        except Exception as e:
            return _ViewInfo(problem=_short(e))
        hard = [p for p in scan.problems if p.verdict is Verdict.DENY]
        if hard:
            return _ViewInfo(problem=hard[0].message)
        # ASK-находки (незнакомый оператор) остаются за представлением и доходят до решения, как у прямого запроса
        return _ViewInfo(
            functions=tuple(scan.functions),
            operators=tuple(scan.operators),
            tables=tuple(scan.bare_tables),
            asks=tuple(scan.problems),
        )

    def _view_closure(self, scan: _Scan) -> tuple[dict[str, None], dict[str, None], list[_Problem], list[tuple[str | None, str]]]:
        """Функции, операторы и находки из всех представлений и политик строк, до которых можно дойти из запроса,
        а также примечания к таблицам (внешняя таблица, колонка пользовательского типа)."""
        funcs: dict[str, None] = {}
        ops: dict[str, None] = {}
        problems: list[_Problem] = []
        seen: set[str] = set()
        touched: list[tuple[str | None, str]] = []
        queue = [(sc, rl, (sc, rl) in scan.only_refs and (sc, rl) not in scan.inh_refs) for sc, rl in scan.bare_tables]
        while queue:
            schema, rel, only = queue.pop()
            touched.append((schema, rel))
            candidates = (
                [f"{schema.lower()}.{rel.lower()}"] if schema else self._by_bare.get(rel.lower(), [])
            )  # без схемы — все одноимённые объекты из всех схем: строже
            for full in candidates:
                if full in seen:
                    continue
                seen.add(full)
                note = self._notes.get(full)
                if note is not None and not (only and note[1] == "foreign_partition"):  # ONLY не читает внешних потомков
                    verdict = Verdict.DENY if note[0] == "deny" else Verdict.ASK
                    problems.append(_Problem(verdict, note[1], note[2], "Попросите человека решить или выберите другую таблицу."))
                infos: list[tuple[str, _ViewInfo, str]] = []
                if full in self._views:
                    infos.append(("Представление", self._views[full], "view_unchecked"))
                for pinfo in self._policies.get(full, ()):
                    infos.append(("Политика строк таблицы", pinfo, "policy_unchecked"))
                for what, info, code in infos:
                    if info.problem:
                        problems.append(
                            _Problem(
                                Verdict.DENY,
                                code,
                                f"{what} {full} не удалось проверить: {info.problem}",
                                "Обратитесь к таблицам напрямую или попросите человека разрешить.",
                            )
                        )
                        continue
                    for f in info.functions:
                        funcs.setdefault(f)
                    for o in info.operators:
                        ops.setdefault(o)
                    problems.extend(info.asks)
                    queue.extend((sc, rl, False) for sc, rl in info.tables)
        return funcs, ops, problems, touched

    def _classify(self, scan: _Scan) -> GuardDecision:
        view_funcs, view_ops, view_problems, _ = self._view_closure(scan)
        problems = list(scan.problems) + view_problems
        for op in {**scan.operators, **view_ops}:
            if op in self._user_operators:
                problems.append(
                    _Problem(
                        Verdict.ASK,
                        "shadowed_operator",
                        f"Оператор {op} определён и в пользовательской схеме: по знаку не отличить.",
                        "Попросите человека разрешить или используйте функцию.",
                    )
                )
        all_funcs = dict(scan.functions)
        for f in view_funcs:
            all_funcs.setdefault(f)
        for f in all_funcs:
            name = f.rpartition(".")[2]
            where = "в запросе или в представлении"
            if is_forbidden_function(name):
                problems.append(
                    _Problem(Verdict.DENY, "forbidden_function", f"Функция {f} запрещена ({where}).", "Уберите её из запроса.")
                )
            elif "." not in f and name in self._user_functions and name not in self._extra:
                problems.append(
                    _Problem(
                        Verdict.ASK,
                        "shadowed_function",
                        f"Имя {f} есть и среди пользовательских функций: по имени не отличить, какая сработает.",
                        "Попросите человека разрешить или используйте другую функцию.",
                    )
                )
            elif "." in f and name in self._ext_functions and name not in self._user_functions:
                continue  # функция проверенного расширения с указанием схемы; одноимённой функции вне расширения нет
            elif "." in f or name not in self._allowed:
                problems.append(
                    _Problem(
                        Verdict.ASK,
                        "unknown_function",
                        f"Функции {f} нет в списке разрешённых ({where}).",
                        "Попросите человека разрешить функцию или используйте разрешённую.",
                    )
                )
        tables = tuple(scan.tables)
        functions = tuple(all_funcs)
        deny = [p for p in problems if p.verdict is Verdict.DENY]
        if deny:
            p = deny[0]
            return GuardDecision(Verdict.DENY, p.code, p.message, p.fix, tables, functions)
        ask = [p for p in problems if p.verdict is Verdict.ASK]
        if ask:
            p = ask[0]
            return GuardDecision(Verdict.ASK, p.code, p.message, p.fix, tables, functions)
        return GuardDecision(Verdict.ALLOW, "ok", tables=tables, functions=functions)


@dataclass(frozen=True, slots=True)
class _ViewInfo:
    functions: tuple[str, ...] = ()
    operators: tuple[str, ...] = ()
    tables: tuple[tuple[str | None, str], ...] = ()
    asks: tuple[_Problem, ...] = ()
    problem: str = ""


_STATEMENT_NAMES = {
    "insert_stmt": "INSERT",
    "update_stmt": "UPDATE",
    "delete_stmt": "DELETE",
    "merge_stmt": "MERGE",
    "drop_stmt": "DROP",
    "create_stmt": "CREATE",
    "copy_stmt": "COPY",
    "do_stmt": "DO",
    "variable_set_stmt": "SET",
    "variable_show_stmt": "SHOW",
    "transaction_stmt": "управление транзакцией",
    "explain_stmt": "EXPLAIN",
    "call_stmt": "CALL",
    "prepare_stmt": "PREPARE",
    "execute_stmt": "EXECUTE",
    "lock_stmt": "LOCK",
    "truncate_stmt": "TRUNCATE",
}


def _deny(code: str, message: str, fix: str = "") -> GuardDecision:
    return GuardDecision(Verdict.DENY, code, message, fix)


def _short(e: BaseException) -> str:
    return str(e).strip().splitlines()[0][:200] if str(e).strip() else type(e).__name__


def _strings(nodes) -> list[str] | None:
    out: list[str] = []
    for n in nodes:
        if n.WhichOneof("node") != "string":
            return None
        out.append(n.string.sval)
    return out


def _visit(msg, scan: _Scan, ctes: frozenset[str], default_schema: str) -> None:
    if scan.problems and any(p.verdict is Verdict.DENY for p in scan.problems):
        return  # отказ уже есть, дальше можно не ходить
    name = msg.DESCRIPTOR.name
    if name == "Node":
        which = msg.WhichOneof("node")
        if which is None:
            return  # пустой узел: так разбор записывает «нет значения», например в RangeFunction
        _visit(getattr(msg, which), scan, ctes, default_schema)
        return
    if name not in _ALLOWED_NODES:
        scan.deny("not_allowed_construct", f"В запросе есть конструкция, которой нет в списке разрешённых: {name}.", "Перепишите запрос обычным SELECT.")
        return

    skip: set[str] = set()
    if name == "SelectStmt":
        if msg.HasField("into_clause"):
            scan.deny("select_into", "SELECT INTO создаёт таблицу.", "Уберите INTO.")
            return
        if len(msg.locking_clause):
            scan.deny("for_update", "FOR UPDATE/SHARE блокирует строки.", "Уберите FOR UPDATE.")
            return
        if msg.HasField("with_clause"):
            skip.add("with_clause")
            wc = msg.with_clause
            names = {c.common_table_expr.ctename for c in wc.ctes}
            if wc.recursive:
                ctes = ctes | names
                for c in wc.ctes:
                    _visit(c, scan, ctes, default_schema)
            else:
                cur = ctes
                for c in wc.ctes:
                    _visit(c, scan, cur, default_schema)
                    cur = cur | {c.common_table_expr.ctename}
                ctes = cur
    elif name == "RangeVar":
        _range_var(msg, scan, ctes, default_schema)
    elif name == "FuncCall":
        _func_call(msg, scan)
    elif name == "A_Expr":
        _operator(msg, scan)
    elif name == "ParamRef":
        if not 1 <= msg.number <= scan.nparams:
            scan.deny("raw_param", "Параметр без привязки.", "Пишите параметры как {{имя}}.")
            return
    elif name == "ColumnDef":
        # «AS t(a int)»: допустимы только имя, тип и правило сортировки; значения по умолчанию, ограничения — нет
        extra = [fd.name for fd, _ in msg.ListFields() if fd.name not in _COLUMN_DEF_OK]
        if extra:
            scan.deny("not_allowed_construct", f"В описании колонки есть лишнее: {', '.join(extra)}.", "Уберите всё, кроме имени и типа.")
            return

    for fd, value in msg.ListFields():
        if fd.name in skip or fd.message_type is None:
            continue
        if hasattr(value, "DESCRIPTOR"):  # одно сообщение
            _visit(value, scan, ctes, default_schema)
            continue
        parts = _name_list(value)
        if parts is not None:  # список имён: оператор, функция, тип, правило сортировки или просто имена колонок
            if not _name_field(name, fd.name, parts, scan):
                return
            continue
        for item in value:  # повторяющееся поле
            _visit(item, scan, ctes, default_schema)


_COLUMN_DEF_OK = frozenset({"colname", "type_name", "is_local", "location", "coll_clause"})

# Поля со списком имён. Что в них стоит, проверяется отдельно (оператор, тип, правило сортировки) или безвредно (имена
# колонок и псевдонимов). Поле с именем, которого здесь нет, — отказ: пропущено два места (ORDER BY … USING, ANY (…)),
# значит, новое или забытое место не должно проходить молча.
_CHECKED_NAME_FIELDS = frozenset(
    {("A_Expr", "name"), ("FuncCall", "funcname"), ("SortBy", "use_op"), ("SubLink", "oper_name"), ("TypeName", "names"), ("CollateClause", "collname")}
)
_HARMLESS_NAME_FIELDS = frozenset(
    {
        ("ColumnRef", "fields"),
        ("Alias", "colnames"),
        ("CommonTableExpr", "aliascolnames"),
        ("CommonTableExpr", "ctecolnames"),
        ("JoinExpr", "using_clause"),
        ("RowExpr", "colnames"),
        ("A_Indirection", "indirection"),
        ("ResTarget", "indirection"),
    }
)


def _name_list(items) -> list[str] | None:
    """Если поле — непустой список из одних имён (String), возвращает их."""
    out = []
    for n in items:
        if n.DESCRIPTOR.name != "Node" or n.WhichOneof("node") != "string":
            return None
        out.append(n.string.sval)
    return out or None


def _name_field(node: str, field: str, parts: list[str], scan: _Scan) -> bool:
    key = (node, field)
    if key in (("A_Expr", "name"), ("FuncCall", "funcname")):
        return True  # разобраны выше, в _operator и _func_call
    if key in (("SortBy", "use_op"), ("SubLink", "oper_name")):
        _check_operator(parts, scan)
        return True
    if key == ("TypeName", "names"):
        if parts[-1].lower() in scan.risky:  # и «pg_catalog.point»: встроенный тип тоже может участвовать в пользовательском приведении
            scan.ask(
                "custom_type",
                f"Тип {'.'.join(parts)} пользовательский: при вводе или приведении запускаются его функции или проверки.",
                "Попросите человека разрешить или используйте обычный тип.",
            )
        return True
    if key == ("CollateClause", "collname"):
        if len(parts) >= 2 and parts[-2] != "pg_catalog":
            scan.ask("custom_collation", f"Правило сортировки {'.'.join(parts)} из пользовательской схемы.", "Используйте обычное правило сортировки.")
        return True
    if key in _HARMLESS_NAME_FIELDS:
        return True
    scan.deny("unknown_name_field", f"В запросе есть список имён в неизвестном месте ({node}.{field}).", "Перепишите запрос обычным SELECT.")
    return False


def _range_var(msg, scan: _Scan, ctes: frozenset[str], default_schema: str) -> None:
    rel, schema = msg.relname, msg.schemaname
    if msg.catalogname:
        scan.deny("cross_database", "Обращение к другой базе.", "Используйте таблицы текущей базы.")
        return
    if not schema and rel in ctes:
        return  # ссылка на WITH, а не на таблицу
    if rel in FORBIDDEN_RELATIONS and schema in ("", "pg_catalog"):
        scan.deny("forbidden_relation", f"Таблица {rel} закрыта: в ней пароли или настройки доступа.", "Не читайте её.")
        return
    full_schema = schema or ("pg_catalog" if rel.startswith("pg_") else default_schema)
    if (
        scan.agent_system_only
        and (full_schema in ("pg_catalog", "information_schema") or full_schema.startswith("pg_"))
        and f"{full_schema}.{rel}" not in AGENT_SYSTEM_TABLES
    ):
        scan.deny(
            "system_catalog",
            f"Системная таблица {full_schema}.{rel} агенту недоступна: в каталоге бывают тексты функций и пароли внутри них.",
            "Спросите про устройство таблиц инструментом схемы или читайте только таблицы проекта.",
        )
        return
    scan.tables.setdefault(f"{full_schema}.{rel}")
    scan.bare_tables.append((schema or None, rel))
    (scan.inh_refs if msg.inh else scan.only_refs).add((schema or None, rel))


def _func_call(msg, scan: _Scan) -> None:
    parts = _strings(msg.funcname)
    if not parts:
        scan.deny("bad_function", "Не удалось прочитать имя функции.")
        return
    name, schema = normalize_function([p for p in parts])
    scan.functions.setdefault(f"{schema}.{name}" if schema else name)


def _operator(msg, scan: _Scan) -> None:
    # AEXPR_OP, OP_ANY, OP_ALL, DISTINCT, NOT_DISTINCT, NULLIF, IN, LIKE, ILIKE, SIMILAR, BETWEEN...
    parts = _strings(msg.name)
    if parts is None or not parts:
        scan.deny("bad_operator", "Не удалось прочитать оператор.")
        return
    _check_operator(parts, scan)


def _check_operator(parts: list[str], scan: _Scan) -> None:
    if len(parts) > 1:
        scan.deny("qualified_operator", "Оператор с указанием схемы (OPERATOR(...)) не разрешён.", "Используйте обычный оператор.")
        return
    op = parts[0]
    scan.operators.setdefault(op)
    # IN, BETWEEN, NULLIF, DISTINCT: в name лежит служебный знак (=, <>, BETWEEN ...)
    if op in ALLOWED_OPERATORS or op.upper() in ("BETWEEN", "NOT BETWEEN", "BETWEEN SYMMETRIC", "NOT BETWEEN SYMMETRIC"):
        return
    scan.ask("unknown_operator", f"Оператора {op} нет в списке разрешённых.", "Используйте функцию или обычный оператор.")

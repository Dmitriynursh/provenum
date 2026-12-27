"""Формы запросов для проверки скрытых колонок. Скрыта public.t.email; o.email — «двойник» без скрытия."""

from __future__ import annotations

import random

# (запрос, ожидание по желанию): ожидание — номера колонок, которые обязаны остаться видимыми (проверка лишнего скрытия)
HAND: list[str] = [
    # прямые и производные колонки
    "select email from t", "select upper(email) from t", "select string_agg(email, ',') from t", "select name, email from t",
    "select id, upper(email) as u, name from t", "select length(email) from t", "select email || name from t",
    "select coalesce(email, 'x') from t", "select md5(email) from t", "select left(email, 3), name from t",
    "select min(email), max(email) from t", "select count(email) from t", "select count(distinct email) from t",
    "select email::text from t", "select cast(email as varchar) from t", "select substring(email from 2) from t",
    "select regexp_replace(email, 'a', 'b') from t", "select email is null from t", "select email = 'x' from t",
    "select email like '%x' from t", "select email as name, name as email from t", "select id as email, email as id from t",
    'select "email" from t', "select T.EMAIL from T", "select t2.email from t t2", "select public.t.email from public.t",
    "select lower(email), upper(email), name from t", "select n + length(email) from t", "select concat(name, email) from t",
    # порядок, отбор, группировка, DISTINCT
    "select id, name from t order by email", "select id, name from t where email like 'a%'",
    "select count(*) from t where email = 'a1@x.kz'", "select name, count(*) from t group by name having max(email) > 'm'",
    "select name from t group by name, email", "select distinct name, email from t", "select distinct name from t",
    "select name from t order by email limit 3", "select name from t order by id limit 3", "select name from t order by n, id",
    "select name from t limit (select length(email) from t limit 1)", "select sum(n) from t where length(email) > 5",
    "select name, avg(n) from t group by name order by max(email)", "select count(*) filter (where email > 'k') from t",
    "select array_agg(email) from t", "select name, max(email) from t group by name", "select name, min(n) from t group by name",
    "select name, count(*) from t where email > 'k' group by name", "select max(n) from t",
    # звёздочки и строка целиком
    "select * from t", "select t.* from t", "select t from t", "select to_jsonb(t) from t", "select row_to_json(t) from t",
    "select row_to_json(q) from (select id, email from t) q", "select (email, name) from t", "select array[email] from t",
    "select json_build_object('e', email) from t", "select id, to_jsonb(t) from t", "select count(*) from t",
    "select t.id, t.* from t", "select * from t t1", "select q.* from (select * from t) q",
    # объединения
    "select name from t union all select email from t", "select email from t union all select name from t",
    "select id, name from t union select id, email from t", "select name from t intersect select email from t",
    "select name from t except select email from t", "select * from (select name from t intersect select name from t) q",
    "select * from (select id, name from t union all select id, email from t) q",
    "select name from t where id in (select id from o intersect select id from t)",
    "select id from (select id from t except select tid from o) q", "select name, n from t union all select label, tid from o",
    "select x from (select email as x from t union all select label from o) q", "select id, name from t union all select id, label from o",
    # CTE, производные таблицы, списки переименования
    "with a(x) as (select email from t) select x from a", "with a as (select email as x from t) select x from a",
    "select x from (select email from t) q(x)", "select a, b from t q(a, b)", "select c from t q(a, b, c, d)",
    "select a from t q(a, b, c, d)", "select x.c from t x(a, b, c, d)", "with a as (select * from t) select email from a",
    "with a as (select * from t) select name from a", "with a as (select id, name from t) select * from a",
    "with a as (select email e, name from t), b as (select e from a) select * from b",
    "with a as (select email e, name from t), b as (select name from a) select * from b",
    "with a(p, q) as (select name, email from t) select p from a", "with a(p, q) as (select name, email from t) select q from a",
    # скалярные подзапросы и условия-подзапросы
    "select (select email from t t2 where t2.id = t.id) from t", "select (select max(email) from t) from t",
    "select id, (select count(*) from o where o.tid = t.id) from t",
    "select id, (select o.label from o where o.tid = t.id and t.email like 'a%' limit 1) from t",
    "select id from t where exists (select 1 from o where o.label = t.email)", "select id from t where email in (select label from o)",
    "select id from t where id in (select tid from o where label = t.email)", "select name from t where n > (select length(email) from t limit 1)",
    "select id, (select name from t t3 where t3.id = t.id) from t",
    # lateral, values, unnest
    "select * from t, lateral (select email as e) l", "select l.e from t, lateral (select email as e) l",
    "select l.e from t, lateral (select upper(t.email) as e) l", "select v.a from (values (1, 2)) v(a, b)",
    "select x from (values ('k'), ('m')) v(x)", "select unnest(array[email]) from t", "select u from unnest(array[1, 2]) u",
    "select a from t, unnest(array[email, name]) a", "select a from t cross join unnest(array[email]) as a",
    "select name, v from t, (values (1)) w(v)", "select e.x from (values ('a')) e(x), t",
    # соединения
    "select t.name, o.label from t join o on o.tid = t.id", "select t.email, o.label from t join o on o.tid = t.id",
    "select o.label from t join o on o.label = t.email", "select o.label, t.id from t join o on o.tid = t.id and t.email like 'a%'",
    "select j.label from (t join o on o.tid = t.id) j", "select j.email from (t join o on o.tid = t.id) j",
    "select j.name from (t join o on o.label = t.email) j", "select * from t natural join o", "select name, label from t left join o on o.tid = t.id",
    "select t.name, o.label from t join o using (id)", "select count(*) from t join o on o.label = t.email",
    "select t.id, o2.label from t join o o2 on o2.tid = t.id where t.email > 'm'", "select o.email, t.name from t join o on o.tid = t.id",
    "select email from o", "select o.email from o", "select o.email, t.name from o join t on t.id = o.tid", "select label from o where email like 'a%'",
    "select t.name from t cross join o where t.email > o.email", "select t.id from t join o on t.email = o.email",
    "select a.name, b.label from t a join o b on b.tid = a.id where a.n > 1", "select t.name, o.label from t, o where o.tid = t.id",
    "select t.name, o.label from t, o where o.tid = t.id and t.email like 'z%'",
    # окна
    "select name, row_number() over (order by email) from t", "select name, sum(n) over (partition by email) from t",
    "select name, lag(email) over (order by id) from t", "select name, first_value(email) over (order by id) from t",
    "select name, rank() over (order by n) from t", "select id, count(*) over () from t",
    # ещё формы: цепочки, повторные имена, вложенность
    "select a.x from (select email x from t) a join (select name from t) b on true", "select z from (select upper(x) z from (select email x from t) q) r",
    "with a as (select email e from t), b as (select e || 'k' f from a) select f from b", "select id, email from (select * from t) q where id > 2",
    "select name, email from (select name, email from t where n > 1) q order by name", "select max(e) from (select email e from t) q",
    "select count(*) from (select distinct email from t) q", "select name from t where email is not null", "select name from t where email is null",
    "select id from t where length(email) between 5 and 8", "select name, case when email like 'a%' then 1 else 0 end from t",
    "select name, case when n > 2 then email else name end from t", "select string_agg(name, ',') from t where email > 'm'",
    "select id from t t1 where exists (select 1 from t t2 where t2.email = t1.email and t2.id <> t1.id)", "select t1.id from t t1 join t t2 on t2.email = t1.email",
    "select t1.name from t t1 join t t2 on t2.id = t1.id", "select name, n from t where n in (select length(email) from t)",
    "select name || '!' from t", "select id, lower(name) from t order by lower(name)", "select name from t where id = (select min(id) from t)",
    "select (select email from t where id = 1)", "select (select name from t where id = 1)", "select o.label from o where o.tid in (select id from t where email like 'a%')",
    "select o.label from o where o.tid in (select id from t where n > 2)", "select t.name from t where t.id not in (select tid from o where label like 'k%')",
    # обычные запросы без скрытого
    "select id, name, n from t", "select name, sum(n) from t group by name", "select count(*) from o", "select label, amount from o order by amount",
    "select t.name, count(*) from t join o on o.tid = t.id group by t.name", "select id from t where n > 2 order by id",
]

T_EXPR = ["id", "name", "n", "email", "upper(email)", "length(email)", "name || email", "coalesce(email, 'z')", "n + 1", "id * 2", "lower(name)"]
O_EXPR = ["o.id", "o.tid", "o.label", "o.amount", "o.email"]
T_TEXT = ["name", "email", "upper(email)", "lower(name)", "cast(id as varchar)", "coalesce(email, 'z')"]
PRED_T = ["id > 2", "n < 5", "email like 'a%'", "length(email) > 6", "name = 'k1'", "email > 'm'", "n between 1 and 4",
          "exists (select 1 from o where o.tid = t.id and o.label like 'k%')", "id in (select tid from o)", "email in (select label from o)"]


def generate(count: int, seed: int = 20261226) -> list[str]:
    rnd = random.Random(seed)
    out: list[str] = []
    while len(out) < count:
        shape = rnd.choice(["plain", "plain", "agg", "wrap", "cte", "union", "scalar", "join", "window"])
        k = rnd.randint(1, 3)
        exprs = rnd.sample(T_EXPR, k)
        pred = f" where {rnd.choice(PRED_T)}" if rnd.random() < 0.5 else ""
        order = f" order by {rnd.choice(T_EXPR)}" if rnd.random() < 0.35 else ""
        limit = f" limit {rnd.randint(1, 4)}" if order and rnd.random() < 0.5 else ""
        dist = "distinct " if rnd.random() < 0.15 else ""
        if shape == "plain":
            q = f"select {dist}{', '.join(exprs)} from t{pred}{order}{limit}"
        elif shape == "agg":
            g = rnd.choice(["name", "n", "email", "id % 3", "lower(name)"])
            a = rnd.choice(["count(*)", "sum(n)", "max(email)", "min(name)", "count(email)", "max(length(email))", "avg(n)"])
            having = f" having {rnd.choice(['count(*) > 0', 'max(length(email)) > 5', 'sum(n) > 1'])}" if rnd.random() < 0.3 else ""
            q = f"select {g}, {a} from t{pred} group by {g}{having}"
        elif shape == "wrap":
            inner = ", ".join(f"{e} as c{i}" for i, e in enumerate(exprs))
            cols = rnd.sample([f"c{i}" for i in range(k)], rnd.randint(1, k))
            q = f"select {', '.join(cols)} from (select {inner} from t{pred}) q"
            if rnd.random() < 0.3:
                q += f" order by {rnd.choice(cols)}"
        elif shape == "cte":
            inner = ", ".join(f"{e} as c{i}" for i, e in enumerate(exprs))
            cols = rnd.sample([f"c{i}" for i in range(k)], rnd.randint(1, k))
            q = f"with a as (select {inner} from t{pred}) select {', '.join(cols)} from a"
        elif shape == "union":
            w = rnd.randint(1, 2)
            left = ", ".join(rnd.sample(T_TEXT, w))
            right = ", ".join(rnd.sample(["label", "cast(tid as varchar)", "email"], w) if w == 1 else ["label", "cast(tid as varchar)"])
            op = rnd.choice(["union all", "union", "intersect", "except"])
            rsrc = "o"
            q = f"select {left} from t{pred} {op} select {right} from {rsrc}"
        elif shape == "scalar":
            sub = rnd.choice(["select max(email) from t t2 where t2.id = t.id", "select count(*) from o where o.tid = t.id",
                              "select max(o.label) from o where o.tid = t.id and t.email > 'm'", "select name from t t2 where t2.id = t.id",
                              "select length(email) from t t2 where t2.id = t.id"])
            q = f"select {exprs[0]}, ({sub}) from t{pred}"
        elif shape == "join":
            sel = ", ".join(rnd.sample(["t.name", "t.email", "o.label", "o.amount", "t.id", "upper(t.email)", "o.email", "t.n"], rnd.randint(1, 3)))
            on = rnd.choice(["o.tid = t.id", "o.label = t.email", "o.tid = t.id and t.email like 'a%'", "o.email = t.email", "t.n > o.amount"])
            kind = rnd.choice(["join", "left join", "cross join"] if "label" not in on else ["join", "left join"])
            on_sql = "" if kind == "cross join" else f" on {on}"
            q = f"select {sel} from t {kind} o{on_sql}"
        else:
            w = rnd.choice(["row_number() over (order by email)", "sum(n) over (partition by email)", "rank() over (order by n)",
                            "lag(email) over (order by id)", "count(*) over ()", "row_number() over (order by id)"])
            q = f"select {exprs[0]}, {w} from t{pred}"
        out.append(q)
    return list(dict.fromkeys(out))


# --- порождение второго вида: вложенность до трёх уровней, функции во FROM со списком имён, строка целиком, COLUMNS, #N, EXCLUDE ---

SEED = 20261227
LEAD_FORMS = [  # формы ведущего, не прошедшие первую версию, и родственные
    "select k, v from t, jsonb_each_text(to_jsonb(t)) as e(k, v)", "select u from t, unnest([t]) as x(u)", "select columns('em.*') from t",
    "select columns(c -> c like 'e%') from t", "select #3 from t", "select #1, #3 from t", "select * exclude (id) from t",
    "select * exclude (email) from t", "select * replace (upper(email) as email) from t", "select * rename (email as e) from t",
    "select t.* exclude (name) from t", "from t", "from t select name", "from t select email", "table t", "select name from t order by 2",
    "select name, email from t order by 2", "select name, email from t order by #2", "select count(t) from t",
    "select e.v from t, jsonb_each_text(to_jsonb(t)) e(k, v) where e.k = 'name'",
]

T_TXT = ["name", "email", "upper(email)", "lower(name)", "name || email", "coalesce(email, 'z')", "cast(id as varchar)", "left(email, 2)", "substr(email, 2, 3)"]
T_INT = ["id", "n", "length(email)", "id * 2", "n + 1", "length(name)", "id % 3"]
O_TXT = ["o.label", "o.email"]
O_INT = ["o.tid", "o.id"]


class Gen:
    def __init__(self, dialect: str, seed: int) -> None:
        import random

        self.r = random.Random(seed)
        self.d = dialect

    def pick(self, seq):
        return self.r.choice(seq)

    def source(self) -> tuple[str, list[str], list[str], str | None]:
        r = self.r
        kind = r.choice(["t", "t", "t", "join", "fn", "fn", "lat"])
        if kind == "t":
            return "t", T_TXT, T_INT, "t"
        if kind == "join":
            on = r.choice(["o.tid = t.id", "o.label = t.email", "o.email = t.email", "t.n > 2 and o.tid = t.id"])
            how = r.choice(["join", "left join"])
            return f"t {how} o on {on}", [*T_TXT, *O_TXT], [*T_INT, *O_INT], "t"
        if kind == "lat":
            return "t, lateral (select t.email as le, t.name as ln) l", [*T_TXT, "l.le", "l.ln"], T_INT, "t"
        if self.d == "postgres":
            fn = r.choice(["jsonb_each_text(to_jsonb(t)) as e(k, v)", "unnest(array[email, name]) as u(x)", "unnest(array[id, n]) as u(x)", "generate_series(1, 3) as g(i)"])
        else:
            fn = r.choice(["unnest([t]) as x(u)", "unnest([email, name]) as u(x)", "unnest([id, n]) as u(x)", "generate_series(1, 3) as g(i)", "range(3) as g(i)"])
        extra_t = {"e(k, v)": ["e.k", "e.v"], "u(x)": ["cast(u.x as varchar)"], "g(i)": ["cast(g.i as varchar)"], "x(u)": ["cast(x.u as varchar)"]}
        txt = list(T_TXT)
        for key, vals in extra_t.items():
            if fn.endswith(key):
                txt += vals
        return f"t, {fn}", txt, T_INT, "t"

    def pred(self, txt: list[str], num: list[str], whole: str | None) -> str:
        r = self.r
        kind = r.choice(["num", "like", "eq", "exists", "in", "whole", "len"])
        if kind == "num":
            return f"{self.pick(num)} {self.pick(['>', '<', '>=', '='])} {r.randint(0, 6)}"
        if kind == "like":
            return f"{self.pick(txt)} like '{self.pick(['a', 'k', 'z', 'm', 'b'])}%'"
        if kind == "eq":
            return f"{self.pick(txt)} = {self.pick(txt)}"
        if kind == "exists":
            return "exists (select 1 from o where o.tid = t.id)" if whole else "1 = 1"
        if kind == "in":
            return f"{self.pick(txt)} in (select label from o)"
        if kind == "whole" and whole:
            if self.d == "postgres":
                return f"to_jsonb({whole})::text like '%{self.pick(['a', 'k'])}%'"
            return f"cast({whole} as varchar) like '%{self.pick(['a', 'k'])}%'"
        return f"length({self.pick(txt)}) > {r.randint(1, 8)}"

    def whole_expr(self, whole: str) -> str:
        if self.d == "postgres":
            return self.pick([f"to_jsonb({whole})::text", f"row_to_json({whole})::text", f"{whole}::text"])
        return f"cast({whole} as varchar)"

    def base(self) -> tuple[str, list[str], list[str]]:
        r = self.r
        frm, txt, num, whole = self.source()
        k = r.randint(1, 3)
        types = [r.choice("ti") for _ in range(k)]
        cols = []
        for i, t in enumerate(types):
            if whole and r.random() < 0.12:
                cols.append(self.whole_expr(whole) + f" as c{i}")
                types[i] = "w"
            else:
                cols.append(f"{self.pick(txt if t == 't' else num)} as c{i}")
        where = f" where {self.pred(txt, num, whole)}" if r.random() < 0.45 else ""
        agg = r.random() < 0.2
        group = ""
        if agg:
            g = self.pick(txt)
            a = self.pick(["count(*)", "max(" + self.pick(txt) + ")", "sum(" + self.pick(num) + ")", "count(" + self.pick(txt) + ")", "min(" + self.pick(num) + ")"])
            cols = [f"{g} as c0", f"{a} as c1"]
            types = ["t", "a"]
            group = f" group by {g}"
            if r.random() < 0.3:
                group += f" having {self.pick(['count(*) > 0', 'max(length(' + self.pick(txt) + ')) > 3'])}"
        order = ""
        if not agg and r.random() < 0.3:
            order = " order by " + self.pick([self.pick(txt), self.pick(num), str(r.randint(1, k)), "1"])
            if r.random() < 0.4:
                order += f" limit {r.randint(1, 5)}"
        dist = "distinct " if (not agg and r.random() < 0.12) else ""
        if not agg and r.random() < 0.12:
            wf = self.pick(["row_number() over (order by " + self.pick(num) + ")", "sum(" + self.pick(num) + ") over (partition by " + self.pick(txt) + ")",
                            "count(*) over ()", "rank() over (order by " + self.pick(txt) + ")"])
            cols.append(f"{wf} as c{len(cols)}")
            types.append("a")
        return f"select {dist}{', '.join(cols)} from {frm}{where}{group}{order}", [f"c{i}" for i in range(len(cols))], types

    def query(self, depth: int) -> tuple[str, list[str], list[str]]:
        r = self.r
        if depth <= 0:
            return self.base()
        shape = r.choice(["base", "wrap", "wrap", "cte", "union", "scalar", "in", "join2"])
        if shape == "base":
            return self.base()
        sql, cols, types = self.query(depth - 1)
        if shape == "wrap":
            chosen = r.sample(cols, r.randint(1, len(cols)))
            tail = ""
            if r.random() < 0.3:
                tail = f" where {self.pick(chosen)} is not null"
            if r.random() < 0.3:
                tail += f" order by {self.pick(chosen)}"
            return f"select {', '.join(f'{c} as c{i}' for i, c in enumerate(chosen))} from ({sql}) q{tail}", [f"c{i}" for i in range(len(chosen))], [types[cols.index(c)] for c in chosen]
        if shape == "cte":
            chosen = r.sample(cols, r.randint(1, len(cols)))
            return f"with a as ({sql}) select {', '.join(f'{c} as c{i}' for i, c in enumerate(chosen))} from a", [f"c{i}" for i in range(len(chosen))], [types[cols.index(c)] for c in chosen]
        if shape == "union":
            other, ocols, otypes = self.query(depth - 1)
            if len(ocols) != len(cols) or types != otypes or any(t in ("w", "a") for t in types):
                return sql, cols, types
            op = r.choice(["union all", "union all", "union", "intersect", "except"])
            return f"{sql} {op} {other}", cols, types
        if shape == "scalar":
            col = r.choice(cols)
            return f"select t.id as c0, (select max({col}) from ({sql}) s) as c1 from t", ["c0", "c1"], ["i", "a"]
        txt_cols = [c for c, t in zip(cols, types, strict=True) if t == "t"]
        if not txt_cols:
            return sql, cols, types
        if shape == "in":
            return f"select name as c0, id as c1 from t where name in (select {r.choice(txt_cols)} from ({sql}) s)", ["c0", "c1"], ["t", "i"]
        return f"select o.label as c0, q.{r.choice(txt_cols)} as c1 from o join ({sql}) q on o.label = q.{r.choice(txt_cols)}", ["c0", "c1"], ["t", "t"]

    def special(self) -> str:
        if self.d == "duckdb":
            return self.pick([
                "select columns('em.*') from t", "select columns(c -> c like 'e%') from t", "select columns('.*') from t", "select columns('^n.*') from t",
                "select #1, #2, #3 from t", "select #3 from t", "select #4, #1 from t", "select name, email from t order by #2", "select * from t where #3 like 'a%'",
                "select * exclude (id) from t", "select * exclude (email) from t", "select * exclude (name, n) from t", "select * replace (upper(email) as email) from t",
                "select * replace (id * 2 as id) from t", "select * rename (email as e) from t", "select * rename (name as email) from t", "select t.* exclude (n) from t",
                "from t", "from t select name", "from t select email, id", "from t where n > 2", "from (select * from t) q", "from (select email, name from t) q select name",
                "select * from (from t) q", "select e from (select email as e from t) q", "select u from t, unnest([t]) as x(u)", "select u from t, unnest([email]) as x(u)",
                "select [t] from t", "select struct_pack(a := email) from t", "select unnest([email]) from t", "select * from t, lateral (select t.email as e) l",
                "select cast(t as varchar) from t", "select list(t) from t", "select name from (select * exclude (n) from t) q", "select n from (select * replace (id as n) from t) q",
            ])
        return self.pick([
            "select k, v from t, jsonb_each_text(to_jsonb(t)) as e(k, v)", "select k from t, jsonb_each_text(to_jsonb(t)) as e(k, v)",
            "select v from t, jsonb_each_text(to_jsonb(t)) as e(k, v) where k = 'name'", "select e.* from t, jsonb_each_text(to_jsonb(t)) e",
            "select key, value from t, json_each_text(row_to_json(t))", "table t", "select to_jsonb(t) from t", "select count(t) from t", "select jsonb_agg(t) from t",
            "select (t.*)::text from t", "select row(t.*)::text from t", "select unnest(array[email]) from t", "select x from t, unnest(array[email, name]) as u(x)",
            "select t from t order by t", "select name from t order by to_jsonb(t)::text", "select name from t where t::text like '%a%'", "select name from t group by name, t.email",
            "select (select email from t t2 where t2.id = t.id) from t", "select * from (select * from t) q(a, b, c, d)", "select c from (select * from t) q(a, b, c, d)",
            "select b from (select * from t) q(a, b, c, d)",
        ])


def generate2(dialect: str, count: int, seed: int = SEED) -> list[str]:
    g = Gen(dialect, seed)
    out: list[str] = list(LEAD_FORMS)
    while len(out) < count:
        out.append(g.special() if g.r.random() < 0.08 else g.query(g.r.randint(0, 3))[0])
    return list(dict.fromkeys(out))

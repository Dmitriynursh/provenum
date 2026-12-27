"""Чтение недоверенных файлов внутри процесса-исполнителя (ТЗ 4.7): CSV, Excel .xlsx, Parquet.

Файл лежит в папке ``in`` (копия, права только у этого сеанса), результат пишется в ``out``. Здесь же проверка всего файла:
типы определяются по всем строкам (а не по первым 20 480), ошибочные строки сохраняются отдельно с причиной, коды с ведущими
нулями остаются текстом. Разбор идёт под AppContainer и Job Object; сам файл недоверенный, поэтому для .xlsx есть защита от
бомб сжатия и объявлений сущностей XML.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import json
import os
import re
import zipfile
from typing import Any

PREVIEW_ROWS = 20
SAMPLE_BYTES = 2 * 1024 * 1024
MAX_XLSX_UNPACKED = 2 * 1024**3
MAX_XLSX_RATIO = 400
MAX_XLSX_CELLS = 60_000_000
_CODE_NAME = re.compile(r"(?i)(иин|бин|инн|iin|\bbin\b|\binn\b|код|артикул|сч[её]т|iban|account|\bsku\b|\bcode\b|passport|паспорт|телефон|phone|штрих|barcode)")
_TOTAL = r"(?i)^\s*(итого|итог|всего|total|grand\s*total|subtotal)(\s|:|$)"
_BOOL_T = ("true", "истина", "да", "yes")
_BOOL_F = ("false", "ложь", "нет", "no")
_DATE_FORMATS = [("%Y-%m-%d", "ymd"), ("%d.%m.%Y", "dmy"), ("%d/%m/%Y", "dmy"), ("%m/%d/%Y", "mdy"), ("%d-%m-%Y", "dmy"), ("%Y/%m/%d", "ymd"),
                 ("%Y.%m.%d", "ymd"), ("%d.%m.%y", "dmy"), ("%m/%d/%y", "mdy")]
_DT_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d/%m/%Y %H:%M:%S",
               "%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f"]
_OUT_TYPES = ("text", "integer", "decimal", "float", "date", "datetime", "boolean")


class FileProblem(Exception):
    """Файл разобрать нельзя; ``code`` постоянный, текст для человека подбирает родитель по коду (каталог analyst.text)."""

    def __init__(self, code: str, **data: Any) -> None:
        super().__init__(code)
        self.code, self.data = code, data


def _q(path: str) -> str:
    return str(path).replace("\\", "/").replace("'", "''")


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_PARSE_CON = None


def parse_con(st) -> Any:
    """Своё соединение для разбора: разрешены только папки in и out, внешний доступ закрыт, настройки заперты."""
    global _PARSE_CON
    if _PARSE_CON is None:
        import duckdb

        con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False, "autoload_known_extensions": False,
                                                 "allow_community_extensions": False, "allow_unsigned_extensions": False})
        tmp = os.path.join(st.scratch_dir, "duck_tmp_parse")
        os.makedirs(tmp, exist_ok=True)
        con.execute(f"SET memory_limit='{max(64, int(st.memory_mb * 0.7))}MB'")
        con.execute(f"SET threads={st.threads}")
        con.execute(f"SET temp_directory='{_q(tmp)}'")
        con.execute("SET allowed_directories=[" + ",".join(f"'{_q(a)}'" for a in (st.in_dir, st.out_dir, tmp)) + "]")
        con.execute("SET enable_external_access=false")
        con.execute("SET lock_configuration=true")
        _PARSE_CON = con
    return _PARSE_CON


class _Problem(ValueError):
    """Отказ по файлу с полным текстом (код и данные для родителя): main.py не обрезает его, как прочие ошибки."""

    full = True


def dispatch(m: dict, st, rid: int) -> dict:
    try:
        return inspect(m, st) if m["op"] == "file_inspect" else convert(m, st)
    except FileProblem as e:
        raise _Problem(f"{e.code}: {json.dumps(e.data, ensure_ascii=False)}") from None


# --- кодировка и разделитель -----------------------------------------------------------------------------------------------


def detect_encoding(path: str) -> tuple[str, str]:
    """(кодировка, как узнали). UTF-8 проверяется по ВСЕМУ файлу."""
    with open(path, "rb") as f:
        head = f.read(4)
        if head.startswith(codecs.BOM_UTF8):
            return "utf-8-sig", "bom"
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return "utf-16", "bom"
        f.seek(0)
        sample = f.read(65536)
    if sample and sample.count(0) / len(sample) > 0.3:
        return ("utf-16-be" if sample[0::2].count(0) > sample[1::2].count(0) else "utf-16-le"), "nul-bytes"
    if sample and sum(1 for b in sample if b < 9 or 14 <= b < 32) / len(sample) > 0.02:
        raise FileProblem("bad_kind")
    dec = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                dec.decode(chunk)
        dec.decode(b"", final=True)
        return "utf-8", "valid"
    except UnicodeDecodeError:
        return "cp1251", "guess"


def _transcode(path: str, enc: str, out: str) -> int:
    """В UTF-8 без BOM. Возвращает число знаков замены."""
    repl = 0
    with open(path, "rb") as fi, open(out, "wb") as fo:
        dec = codecs.getincrementaldecoder(enc)(errors="replace")
        while chunk := fi.read(1 << 20):
            text = dec.decode(chunk)
            repl += text.count("\ufffd")
            fo.write(text.encode("utf-8"))
        text = dec.decode(b"", final=True)
        repl += text.count("\ufffd")
        fo.write(text.encode("utf-8"))
    return repl


def detect_delimiter(path_utf8: str) -> str:
    with open(path_utf8, "r", encoding="utf-8", errors="replace", newline="") as f:
        lines = f.read(SAMPLE_BYTES).splitlines()[:300]
    best, best_score = ",", -1.0
    for d in (";", ",", "\t", "|"):
        counts = [len(row) for row in csv.reader(lines, delimiter=d)]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        if mode < 2:
            continue
        score = counts.count(mode) / len(counts) * min(mode, 50)
        if score > best_score + 1e-9:
            best, best_score = d, score
    return best


def _ncols(path_utf8: str, delim: str) -> int:
    """Число колонок: самое частое среди первых строк (редкие строки с лишними полями уйдут в ошибки, а не раздвинут таблицу)."""
    counts: dict[int, int] = {}
    first = 0
    with open(path_utf8, "r", encoding="utf-8", errors="replace", newline="") as f:
        for i, row in enumerate(csv.reader(f, delimiter=delim)):
            if row:
                first = first or len(row)
                counts[len(row)] = counts.get(len(row), 0) + 1
            if i >= 3000:
                break
    return max(max(counts, key=lambda k: (counts[k], k)), first) if counts else 1


# --- «сырая» таблица: все значения как текст ---------------------------------------------------------------------------------


class _Raw:
    def __init__(self, con, path: str, delim: str, ncols: int, quoted: bool = True) -> None:
        self.con, self.ncols = con, ncols
        for kind in ("TABLE", "VIEW"):
            try:
                con.execute(f"DROP {kind} IF EXISTS rawn")
            except Exception:  # noqa: BLE001
                pass
        cols = ", ".join(f"'c{i}': 'VARCHAR'" for i in range(ncols))
        d = "\t" if delim == "\t" else delim
        con.execute(
            "CREATE TEMP TABLE rawn AS SELECT row_number() OVER () AS rid, * FROM read_csv("
            f"'{_q(path)}', delim='{d}', quote='\"', escape='\"', header=false, auto_detect=false, columns={{{cols}}}, "
            f"nullstr='@@provenum_null@@', null_padding=true, ignore_errors=true, parallel={'false' if quoted else 'true'}, store_rejects=true, rejects_table='reject_errors', max_line_size=16777216)")

    def head(self, n: int) -> list[list[str | None]]:
        return [list(r[1:]) for r in self.con.execute(f"SELECT * FROM rawn ORDER BY rid LIMIT {n}").fetchall()]

    def data(self, start: int) -> None:
        self.con.execute(f"CREATE OR REPLACE TEMP VIEW rawd AS SELECT * FROM rawn WHERE rid > {start}")


_MARKERS = ("-", "–", "—", "n/a", "na", "null", "none", "nan", "#n/a", "н/д", "нет данных")
_MK = ",".join(repr(x) for x in _MARKERS)
# число с единицей: «1500 KZT», «20 $», «₸1500», «5 кг», «300 г», «(7) USD», «(7 USD)»; единица без цифр, пробелов и знака процента
_NUMBER_RE = r"[+-]?[0-9](?:[0-9 \x{a0}.,]*[0-9])?"
_NUMP_RE = r"\(\s*" + _NUMBER_RE + r"\s*\)|" + _NUMBER_RE  # число, возможно в скобках (минус)
_UNIT_RE = r"[\p{L}₸$€₽£¥°][\p{L}₸$€₽£¥°./]*"
_UNIT_A = r"^\s*(" + _NUMP_RE + r")\s*(" + _UNIT_RE + r")\s*$"  # число, потом единица: группы 1 и 2
_UNIT_AO = r"^\s*\(\s*(" + _NUMBER_RE + r")\s*(" + _UNIT_RE + r")\s*\)\s*$"  # всё в скобках: «(7 USD)»
_UNIT_B = r"^\s*([₸$€₽£¥]|[A-Za-z]{3})\s*(" + _NUMP_RE + r")\s*$"  # знак или код валюты, потом число: группы 1 и 2
_SURE = {"₸": "KZT", "€": "EUR", "₽": "RUB"}  # знаки, у которых валюта одна: приводим к коду сразу
_AMBIG = {"$": "USD", "£": "GBP", "¥": "JPY"}  # у знака несколько валют (доллары США, Канады, Австралии...): к коду только по выбору человека
_CODES = ("KZT", "USD", "EUR", "RUB", "GBP", "CNY", "JPY", "UZS", "KGS", "TRY", "CHF", "AED", "UAH", "BYN", "GEL", "AMD", "AZN", "PLN", "CZK", "INR", "CAD", "AUD")


def _raw(i: int, opt: dict | None = None) -> str:
    v = f"nullif(trim(c{i}), '')"
    return f"CASE WHEN lower({v}) IN ({_MK}) THEN NULL ELSE {v} END" if opt and opt.get("marker") else v


def _unit_parts(i: int, opt: dict | None = None) -> tuple[str, str]:
    """(число, единица) из ячейки; единица приведена: однозначные знаки (₸ € ₽) в коды, коды в верхний регистр, знаки «$ £ ¥» как написаны,
    а по выбору человека (opt["iso_signs"]) в USD, GBP, JPY."""
    r = _raw(i, opt)
    codes = ",".join(repr(c) for c in _CODES)
    signs = ",".join(repr(k) for k in (*_SURE, *_AMBIG))
    b_ok = f"(regexp_extract({r}, '{_UNIT_B}', 1) IN ({signs}) OR upper(regexp_extract({r}, '{_UNIT_B}', 1)) IN ({codes}))"
    num = (f"coalesce(nullif(regexp_extract({r}, '{_UNIT_A}', 1), ''), "
           f"CASE WHEN regexp_matches({r}, '{_UNIT_AO}') THEN '(' || regexp_extract({r}, '{_UNIT_AO}', 1) || ')' END, "
           f"CASE WHEN {b_ok} THEN nullif(regexp_extract({r}, '{_UNIT_B}', 2), '') END)")
    unit = (f"coalesce(nullif(regexp_extract({r}, '{_UNIT_A}', 2), ''), nullif(regexp_extract({r}, '{_UNIT_AO}', 2), ''), "
            f"CASE WHEN {b_ok} THEN nullif(regexp_extract({r}, '{_UNIT_B}', 1), '') END)")
    table = dict(_SURE)
    if opt and opt.get("iso_signs"):
        table.update(_AMBIG)
    mapped = "CASE " + " ".join(f"WHEN {unit} = '{k}' THEN '{v}'" for k, v in table.items()) + f" WHEN upper({unit}) IN ({codes}) THEN upper({unit}) ELSE {unit} END"
    return num, mapped


def _unit_shaped(r: str) -> str:
    """Дешёвое условие «похоже на число с единицей»: коротко, цифра в начале (после знака или кода валюты) или в конце (перед единицей)."""
    return (f"(length({r}) <= 40 AND ({r} ~ '^[(]?[+-]?[0-9]' OR {r} ~ '^[₸$€₽£¥A-Za-z]{{1,3}} ?[(]?[+-]?[0-9]') "
            f"AND {r} ~ '[^0-9 .,+()%\\x{{a0}}-]')")


def _unit_matches(i: int) -> str:
    """Дорогой разбор только у ячеек подходящей формы: чисто числовые и длинные текстовые колонки его не платят."""
    num, _ = _unit_parts(i)
    r = _raw(i)
    return f"(CASE WHEN {_unit_shaped(r)} THEN {num} IS NOT NULL ELSE false END)"


_NUM = {
    "int": r"^[+-]?(0|[1-9][0-9]{0,17})$",
    "lz": r"^[+-]?0[0-9]+$",
    "ru": r"^[+-]?[0-9]{1,3}(\.[0-9]{3})+,[0-9]+$",
    "en": r"^[+-]?[0-9]{1,3}(,[0-9]{3})+\.[0-9]+$",
    "tc": r"^[+-]?[0-9]{1,3}(,[0-9]{3}){2,}$",
    "td": r"^[+-]?[0-9]{1,3}(\.[0-9]{3}){2,}$",
    "c1": r"^[+-]?[0-9]+,[0-9]+$",
    "d1": r"^[+-]?[0-9]+\.[0-9]+$",
    "c1a": r"^[+-]?[1-9][0-9]{0,2},[0-9]{3}$",
    "d1a": r"^[+-]?[1-9][0-9]{0,2}\.[0-9]{3}$",
}
_EXPLAINING = ("empty_mark", "paren_neg", "percent", "number_unit", "unit_sign", "number_sep", "date_order", "date_forms")
_COL_ANSWERS = ("number_sep", "date_order", "date_forms", "number_unit", "unit_sign", "empty_mark", "paren_neg", "percent", "type_errors")


def _sp(x: str) -> str:
    return f"replace(replace(replace({x}, ' ', ''), chr(160), ''), chr(8239), '')"


def _base(i: int, opt: dict) -> str:
    v = f"nullif(trim({_unit_parts(i, opt)[0]}), '')" if opt.get("unit") else f"nullif(trim(c{i}), '')"
    return f"CASE WHEN lower({v}) IN ({_MK}) THEN NULL ELSE {v} END" if opt.get("marker") else v


def _w(i: int, opt: dict) -> str:
    """Значение без пробелов-разделителей; по ответам человека: скобки как минус, знак процента убран."""
    w = _sp(_base(i, opt))
    if opt.get("paren"):
        w = f"regexp_replace({w}, '^\\(([^()]*)\\)$', '-\\1')"
    if opt.get("percent"):
        w = f"regexp_replace({w}, '%$', '')"
    return w


def _nv(i: int, t: dict) -> str:
    """Запись числа приведена к «-123.45» с учётом найденных знаков тысяч и дроби."""
    nv = _w(i, t.get("opt", {}))
    if t.get("thou"):
        nv = f"replace({nv}, '{t['thou']}', '')"
    if t.get("dec") and t["dec"] != ".":
        nv = f"replace({nv}, '{t['dec']}', '.')"
    return nv


def _first_cells(ncols: int) -> str:
    cells = ["nullif(trim(c0), '')"] + (["nullif(trim(c1), '')"] if ncols > 1 else [])
    return "coalesce(" + ", ".join(cells) + ", '')"


def _stat_exprs(i: int, opt: dict) -> list[str]:
    v, w = _base(i, opt), _w(i, opt)
    boolw = ",".join(repr(x) for x in _BOOL_T + _BOOL_F)
    w0 = _sp(_base(i, {}))
    out = [f"count({v}) AS ne{i}"]
    for k, pat in _NUM.items():
        out.append(f"count(CASE WHEN {w} ~ '{pat}' THEN 1 END) AS {k}{i}")
    out += [
        f"count(CASE WHEN lower({v}) IN ({boolw}) THEN 1 END) AS bool{i}",
        f"coalesce(max(length({w})), 0) AS ml{i}", f"coalesce(min(length({w})), 0) AS mnl{i}",
        f"count(CASE WHEN {w} ~ '^[0-9]+$' THEN 1 END) AS digits{i}",
        f"count(CASE WHEN {v} ~ '^[0-9]{{1,4}}[-./][0-9]{{1,2}}[-./][0-9]{{1,4}}([ T][0-9]{{1,2}}:[0-9]{{2}}.*)?$' THEN 1 END) AS dl{i}",
        # что мешает числу: пустые метки, минус в скобках, проценты (считаются по сырым значениям)
        f"count(CASE WHEN lower({_base(i, {})}) IN ({_MK}) THEN 1 END) AS cmark{i}",
        f"count(CASE WHEN {w0} ~ '^\\([^()]*[0-9][^()]*\\)$' THEN 1 END) AS cparen{i}",
        f"count(CASE WHEN {w0} ~ '^[+-]?[0-9][0-9.,]*%$' THEN 1 END) AS cpct{i}",
        f"count({_raw(i)}) AS nr{i}",
        f"count(CASE WHEN {_raw(i)} ~ '[(]' AND {_unit_shaped(_raw(i))} AND {_unit_parts(i)[0]} ~ '^[(].*[)]$' THEN 1 END) AS cparen_u{i}",
        f"count(CASE WHEN {_unit_matches(i)} THEN 1 END) AS um{i}",
    ]
    return out


def _col_stats(con, i: int, opt: dict) -> dict:
    cur = con.execute(f"SELECT {', '.join(_stat_exprs(i, opt))} FROM rawp")
    return dict(zip([d[0] for d in cur.description], cur.fetchone(), strict=True))


def _profile(con, ncols: int, opts: list[dict]) -> dict:
    """Проход по ВСЕМУ файлу. Фаза 1: числа, коды, логические; фаза 2 только для колонок, похожих на даты: форматы дат."""
    sel = ["count(*) AS n"]
    for i in range(ncols):
        sel += _stat_exprs(i, opts[i])
    cur = con.execute(f"SELECT {', '.join(sel)} FROM rawp")
    prof = dict(zip([d[0] for d in cur.description], cur.fetchone(), strict=True))
    need = [i for i in range(ncols) if prof[f"ne{i}"] and prof[f"dl{i}"] >= prof[f"ne{i}"] * 0.5]
    for i in need:
        v = f"nullif(trim(c{i}), '')"
        # форматы-кандидаты по выборке различных значений; по ВСЕМ строкам проверяются только они
        smp = f"(SELECT DISTINCT {v} AS v FROM rawp WHERE {v} IS NOT NULL LIMIT 20000)"
        parts = ["count(*) AS n"]
        for k, (fmt, _) in enumerate(_DATE_FORMATS):
            parts.append(f"count(CASE WHEN v !~ '[0-9]{{1,2}}:[0-9]{{2}}' AND try_strptime(v, '{fmt}') IS NOT NULL THEN 1 END) AS d{k}")
        for k, fmt in enumerate(_DT_FORMATS):
            parts.append(f"count(try_strptime(v, '{fmt}')) AS t{k}")
        r = con.execute(f"SELECT {', '.join(parts)} FROM {smp}").fetchone()
        n_s = r[0]
        nd = len(_DATE_FORMATS)
        dk = sorted((k for k in range(nd) if n_s and r[1 + k] >= n_s * 0.1), key=lambda k: -r[1 + k])[:4]
        tk = sorted((k for k in range(len(_DT_FORMATS)) if n_s and r[1 + nd + k] >= n_s * 0.1), key=lambda k: -r[1 + nd + k])[:3]
        prof[f"dk{i}"] = list(dk)
        sel = [f"count(CASE WHEN {v} !~ '[0-9]{{1,2}}:[0-9]{{2}}' AND try_strptime({v}, '{_DATE_FORMATS[k][0]}') IS NOT NULL THEN 1 END) AS d{k}_{i}" for k in dk]
        sel += [f"count(try_strptime({v}, '{_DT_FORMATS[k]}')) AS t{k}_{i}" for k in tk]
        if len(dk) >= 2:  # значения, подходящие хотя бы под один из форматов (смесь «день/месяц» и «месяц/день»)
            cond = " OR ".join(f"try_strptime({v}, '{_DATE_FORMATS[k][0]}') IS NOT NULL" for k in dk)
            sel.append(f"count(CASE WHEN {v} !~ '[0-9]{{1,2}}:[0-9]{{2}}' AND ({cond}) THEN 1 END) AS du{i}")
        if sel:
            cur = con.execute(f"SELECT {', '.join(sel)} FROM rawp")
            prof.update(zip([d[0] for d in cur.description], cur.fetchone(), strict=True))
    return prof


def _numeric(p: dict, i: int, thr: float, sep_answer: str | None) -> dict:
    """Читается ли колонка как число и какими знаками тысяч и дроби. Неоднозначное («1,101» везде ровно три цифры) возвращает ``ambiguous``."""
    g = lambda k: p.get(f"{k}{i}", 0)  # noqa: E731
    ne = g("ne")
    res: dict = {"ok": False, "valid": 0}
    if not ne:
        return res
    ru, en, tc, td, c1, d1, c1a, d1a, iv = g("ru"), g("en"), g("tc"), g("td"), g("c1"), g("d1"), g("c1a"), g("d1a"), g("int")
    dec = thou = amb = None
    if ru and en:
        return {**res, "mixed": True}
    if en or tc:
        dec, thou = ".", ","
    elif ru or td:
        dec, thou = ",", "."
    elif c1 and d1:
        if c1 == c1a:
            dec, thou = ".", ","
        elif d1 == d1a:
            dec, thou = ",", "."
        else:
            return {**res, "mixed": True}
    elif c1:
        if c1 == c1a:
            amb = ","
        else:
            dec = ","
    elif d1:
        if d1 == d1a:
            amb = "."
        else:
            dec = "."
    if amb:
        if sep_answer == "thousands":
            thou = amb
        elif sep_answer == "fraction":
            dec = amb
        else:
            others = iv + (c1a if amb == "," else d1a)
            return {**res, "ambiguous": amb, "amb": amb, "valid": others} if others >= ne * thr else {**res, "valid": others}
    classes = {(",", "."): [ru, td, c1, d1a], (".", ","): [en, tc, d1, c1a], (",", None): [c1], (".", None): [d1], (None, ","): [tc, c1a],
               (None, "."): [td, d1a], (None, None): []}[(dec, thou)]
    valid = iv + sum(classes)
    isdec = (dec == "," and (ru or c1)) or (dec == "." and (en or d1))
    return {"ok": valid >= ne * thr and valid > 0, "valid": valid, "dec": dec, "thou": thou, "decimal": bool(isdec), "amb": amb}


def _aget(ans: dict, qid: str, code: str) -> str | None:
    return ans.get(qid) or ans.get(code)


def T(key: str, **params: Any) -> dict:
    """Текст для человека как ключ каталога и параметры: подставляет родитель (analyst.text), здесь каталога нет."""
    return {"key": key, "params": params}


def _ch(cid: str, key: str, example: Any = None, **params: Any) -> dict:
    out: dict = {"id": cid, "label": T(key, **params)}
    if example is not None:
        out["example"] = example
    return out


def _issue(code: str, name: str | None, key: str, choices: list[dict] | None = None, required: bool = False, **params: Any) -> dict:
    iss: dict = {"id": f"{code}:{name}" if name else code, "code": code, "message": T(key, **({"col": name} if name else {}), **params), "required": required}
    if name:
        iss["column"] = name
    if choices:
        iss["choices"] = choices
        iss["reinspect"] = True  # ответ меняет имена, типы или строки: окно зовёт осмотр заново с ответами
    return iss


def _opts_from_answers(names: list[str], ans: dict) -> list[dict]:
    out = []
    for n in names:
        o: dict = {}
        if _aget(ans, f"empty_mark:{n}", "empty_mark") == "empty":
            o["marker"] = True
        if _aget(ans, f"paren_neg:{n}", "paren_neg") == "negative":
            o["paren"] = True
        pc = _aget(ans, f"percent:{n}", "percent")
        if pc in ("number", "fraction"):
            o["percent"] = pc
        if _aget(ans, f"number_unit:{n}", "number_unit") == "split":
            o["unit"] = True
        if _aget(ans, f"unit_sign:{n}", "unit_sign") == "iso":
            o["iso_signs"] = True
        out.append(o)
    return out


def _example(con, i: int, opt: dict, key: str) -> str | None:
    r = con.execute(f"SELECT {_w(i, opt)} FROM rawp WHERE {_w(i, opt)} ~ '{_NUM[key]}' LIMIT 1").fetchone()
    return r[0] if r else None


def _sep_issue(con, i: int, opt: dict, name: str, c: str, answered: bool) -> dict:
    ex = _example(con, i, opt, "c1a" if c == "," else "d1a") or f"1{c}101"
    th, fr = ex.replace(c, ""), ex.replace(c, ".")
    return _issue("number_sep", name, "file_q_number_sep", [_ch("thousands", "file_c_thousands", th, ex=ex, th=th), _ch("fraction", "file_c_fraction", fr, ex=ex, fr=fr)],
                  not answered, c=c, ex=ex, th=th, fr=fr)


def _date_t(d) -> dict:
    return T("file_date", d=d.day, y=d.year, month=T(f"file_month_{d.month}"))


def _decide_core(con, p: dict, i: int, name: str, ans: dict, opt: dict, demote: bool) -> dict:
    """Тип колонки по всем значениям. Всё, что может изменить число или потерять строку, без ответа человека становится обязательным вопросом;
    отвеченный вопрос остаётся в списке (с тем же id), чтобы человек мог передумать."""
    ne = p[f"ne{i}"]
    text: dict = {"type": "text", "issues": [], "opt": opt}
    if ne == 0:
        return text
    lz, dig = p[f"lz{i}"], p[f"digits{i}"]
    code_like = bool(_CODE_NAME.search(name or ""))
    same_len = p[f"ml{i}"] == p[f"mnl{i}"] and p[f"ml{i}"] >= 8 and dig == ne
    if (code_like or lz or same_len) and dig >= max(1, int(ne * 0.9)):
        return {**text, "issues": [_issue("code_as_text", name, "file_q_code_as_text")]}
    thr = 1.0 if demote else 0.98
    if p[f"bool{i}"] == ne:
        return {**text, "type": "boolean"}
    sep = _aget(ans, f"number_sep:{name}", "number_sep")
    nm = _numeric(p, i, thr, sep)
    sep_issue = _sep_issue(con, i, opt, name, nm["amb"], sep in ("thousands", "fraction")) if nm.get("amb") else None
    if nm["ok"]:
        t = {**text, "type": "decimal" if nm["decimal"] or opt.get("percent") == "fraction" else "integer", "dec": nm["dec"], "thou": nm["thou"],
             "bad": ne - nm["valid"], "numeric": True}
        if sep_issue:
            t["issues"].append(sep_issue)
        t["issues"] += _hint_questions(con, p, i, name, opt, thr, clean=t["bad"] == 0, ans=ans)
        return t
    if nm.get("ambiguous"):
        return {**text, "type": "decimal", "issues": [sep_issue]}
    iss = _hint_questions(con, p, i, name, opt, thr, clean=False, ans=ans)
    if nm.get("mixed") and not iss:
        iss.append(_issue("number_mixed", name, "file_q_number_mixed"))
    if (not iss or opt.get("unit")) and not demote and not nm.get("mixed") and nm.get("valid", 0) >= ne * 0.5:
        # в основном числа, но есть значения особого вида: не уводим всю колонку в текст молча, а считаем числом и спрашиваем про то, что не подошло (type_errors)
        return {**text, "type": "decimal" if nm.get("decimal") or opt.get("percent") == "fraction" else "integer", "dec": nm.get("dec"), "thou": nm.get("thou"),
                "bad": ne - nm["valid"], "numeric": True, "issues": list(iss)}
    if not iss:
        best = sorted(((p.get(f"d{k}_{i}", 0), k) for k in range(len(_DATE_FORMATS))), reverse=True)
        if best[0][0] and best[0][0] >= ne * thr:
            top = best[0][0]
            cands = [k for c, k in best if c == top]
            orders = {_DATE_FORMATS[k][1] for k in cands}
            if "dmy" in orders and "mdy" in orders:
                pick = _aget(ans, f"date_order:{name}", "date_order")
                kd = next(x for x in cands if _DATE_FORMATS[x][1] == "dmy")
                km = next(x for x in cands if _DATE_FORMATS[x][1] == "mdy")
                chosen = km if pick == "mdy" else kd
                t = {**text, "type": "date", "fmt": _DATE_FORMATS[chosen][0], "bad": ne - top}
                q = _order_issue(con, i, name, _DATE_FORMATS[kd][0], _DATE_FORMATS[km][0], pick)
                if q is not None:  # если во всех значениях день равен месяцу, оба порядка дают одно и то же и вопрос не нужен
                    t["issues"] = [q]
                return t
            return {**text, "type": "date", "fmt": _DATE_FORMATS[cands[0]][0], "bad": ne - top}
        if p.get(f"du{i}", 0) >= ne * thr:
            return _date_forms(con, p, i, name, ans, ne, thr, text)
        bt = sorted(((p.get(f"t{k}_{i}", 0), k) for k in range(len(_DT_FORMATS))), reverse=True)
        if bt[0][0] and bt[0][0] >= ne * thr:
            return {**text, "type": "datetime", "fmt": _DT_FORMATS[bt[0][1]], "bad": ne - bt[0][0]}
        if not demote and best[0][0] and best[0][0] >= ne * 0.5 and not {"dmy", "mdy"} <= {_DATE_FORMATS[k][1] for c, k in best if c == best[0][0]}:
            return {**text, "type": "date", "fmt": _DATE_FORMATS[best[0][1]][0], "bad": ne - best[0][0]}  # в основном даты: вопрос о том, что не подошло
    return {**text, "issues": iss}


def _order_issue(con, i: int, name: str, fd: str, fm: str, pick: str | None) -> dict | None:
    """Вопрос о порядке «день-месяц»: пример берётся из первого значения, где порядки дают разные даты; нет такого значения — вопрос не нужен."""
    v0 = f"nullif(trim(c{i}), '')"
    row = con.execute(
        f"SELECT {v0}, CAST(try_strptime({v0}, '{fd}') AS DATE), CAST(try_strptime({v0}, '{fm}') AS DATE) FROM rawp "
        f"WHERE {v0} IS NOT NULL AND try_strptime({v0}, '{fd}') IS NOT NULL AND try_strptime({v0}, '{fm}') IS NOT NULL "
        f"AND try_strptime({v0}, '{fd}') <> try_strptime({v0}, '{fm}') LIMIT 1").fetchone()
    if row is None:
        return None
    return _issue("date_order", name, "file_q_date_order",
                  [_ch("dmy", "file_c_date_dmy", _date_t(row[1]), ex=row[0], d=_date_t(row[1])), _ch("mdy", "file_c_date_mdy", _date_t(row[2]), ex=row[0], d=_date_t(row[2]))],
                  pick not in ("dmy", "mdy"), ex=row[0])


def _date_forms(con, p: dict, i: int, name: str, ans: dict, ne: int, thr: float, text: dict) -> dict:
    """В колонке несколько записей даты («2024-03-05» и «05.03.2024»). Однозначные формы можно читать вместе (вопрос date_forms). Если среди форм есть
    двусмысленная (день и месяц), сначала вопрос о её порядке; если порядок перемешан в самих значениях, колонка остаётся текстом с пояснением."""
    shape = lambda f: f.replace("%d", "%x").replace("%m", "%x")  # noqa: E731
    groups: dict[str, list[tuple[int, str, str]]] = {}
    for k in p.get(f"dk{i}", []):
        groups.setdefault(shape(_DATE_FORMATS[k][0]), []).append((k, _DATE_FORMATS[k][0], _DATE_FORMATS[k][1]))
    pick = _aget(ans, f"date_order:{name}", "date_order")
    v0 = f"nullif(trim(c{i}), '')"
    chosen: list[tuple[int, str, str]] = []
    extra: list[dict] = []
    for items in groups.values():
        orders = {o for _, _, o in items}
        if "dmy" in orders and "mdy" in orders:
            fd = next(f for _, f, o in items if o == "dmy")
            fm = next(f for _, f, o in items if o == "mdy")
            only_d = con.execute(f"SELECT count(*) FROM rawp WHERE try_strptime({v0}, '{fd}') IS NOT NULL AND try_strptime({v0}, '{fm}') IS NULL").fetchone()[0]
            only_m = con.execute(f"SELECT count(*) FROM rawp WHERE try_strptime({v0}, '{fm}') IS NOT NULL AND try_strptime({v0}, '{fd}') IS NULL").fetchone()[0]
            if only_d and only_m:  # в самих значениях порядок перемешан: угадывать нельзя
                return {**text, "issues": [_issue("date_mixed", name, "file_q_date_mixed")]}
            if only_d or only_m:  # данные сами показывают порядок: у части значений день больше 12 и одна запись невозможна
                items = [it for it in items if it[2] == ("dmy" if only_d else "mdy")][:1]
            else:  # все значения читаются обоими порядками: нужен ответ
                q = _order_issue(con, i, name, fd, fm, pick)
                if q is not None:
                    extra.append(q)
                items = [it for it in items if it[2] == (pick if pick in ("dmy", "mdy") else "dmy")][:1]
        chosen.append(items[0])
    if any(q["required"] for q in extra):
        return {**text, "type": "date", "fmt": chosen[0][1], "issues": extra}
    conds = " OR ".join(f"try_strptime({v0}, '{f}') IS NOT NULL" for _, f, _ in chosen)
    covered = con.execute(f"SELECT count(*) FROM rawp WHERE {v0} IS NOT NULL AND ({conds})").fetchone()[0]
    if len(chosen) < 2 or covered < ne * 0.5:
        return {**text, "issues": [*extra, _issue("date_mixed", name, "file_q_date_mixed")]}
    forms, examples = [], []
    for k, f, _ in chosen:
        n = p.get(f"d{k}_{i}", 0)
        r = con.execute(f"SELECT {v0}, CAST(try_strptime({v0}, '{f}') AS DATE) FROM rawp WHERE try_strptime({v0}, '{f}') IS NOT NULL LIMIT 1").fetchone()
        forms.append(f"«{r[0]}» — {n}")
        examples.append(str(r[1]))
    answer = _aget(ans, f"date_forms:{name}", "date_forms")
    whole = covered >= ne * thr  # колонка состоит из дат целиком: без ответа она осталась бы текстом, хотя человек уже сказал, как читать даты
    iss = _issue("date_forms", name, "file_q_date_forms", [_ch("both", "file_c_dates_both", ", ".join(examples), forms="; ".join(forms)), _ch("text", "file_c_text")],
                 whole and answer not in ("both", "text"), forms="; ".join(forms))
    if answer == "both":
        return {**text, "type": "date", "fmt": chosen[0][1], "fmts": [f for _, f, _ in chosen], "bad": ne - covered, "issues": [*extra, iss]}
    return {**text, "issues": [*extra, iss]}


def _unit_info(con, i: int, opt: dict) -> dict:
    """Какие единицы в колонке (с числом ячеек), сколько ячеек не разобрано (без пустых обозначений «-», «н/д»: о них отдельный вопрос) и пример."""
    num, unit = _unit_parts(i, {**opt, "iso_signs": False})
    r = _raw(i, opt)
    units = con.execute(f"SELECT u, count(*) FROM (SELECT {unit} AS u FROM rawp WHERE {r} IS NOT NULL AND {num} IS NOT NULL) GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 8").fetchall()
    ex = con.execute(f"SELECT {r} FROM rawp WHERE {num} IS NOT NULL LIMIT 1").fetchone()
    bad = con.execute(f"SELECT count(*), min({r}) FROM rawp WHERE {r} IS NOT NULL AND {num} IS NULL AND lower({r}) NOT IN ({_MK})").fetchone()
    allbad = con.execute(f"SELECT count(*) FROM rawp WHERE {r} IS NOT NULL AND {num} IS NULL").fetchone()[0]
    return {"units": [(u, n) for u, n in units], "example": ex[0] if ex else "", "unparsed": bad[0], "unparsed_ex": bad[1] or "", "unparsed_all": allbad}


def _decide(con, p: dict, i: int, name: str, ans: dict, opt: dict, demote: bool) -> dict:
    """Колонка вида «число + единица»: вопрос разделить на число и единицу или оставить текстом (обязательный, пока нет ответа)."""
    nr = p[f"nr{i}"] - p[f"cmark{i}"]  # пустые обозначения («-», «н/д») не считаются против колонки
    if nr <= 0 or (p[f"um{i}"] < nr * 0.6 and not opt.get("unit")) or code_like_name(name):
        return _decide_core(con, p, i, name, ans, opt, demote)
    info = _unit_info(con, i, opt)
    if not info["units"]:
        return _decide_core(con, p, i, name, ans, opt, demote)
    choice = _aget(ans, f"number_unit:{name}", "number_unit")
    names_u = [u for u, _ in info["units"]]
    cur = all(u in _CODES or u in _SURE or u in _AMBIG for u in names_u)
    ucol = f"{name}_currency" if cur else f"{name}_unit"
    shown = ", ".join(f"{u}: {n}" for u, n in info["units"]) if len(info["units"]) > 1 else info["units"][0][0]
    unparsed = T("file_note_unparsed", n=info["unparsed"], ex=info["unparsed_ex"]) if info["unparsed"] else ""
    one = len(info["units"]) == 1
    iss = _issue("number_unit", name, "file_q_number_unit",
                 [_ch("split", "file_c_unit_split_one" if one else "file_c_unit_split", f"{info['example']} → {name}, {ucol}", col=name, ucol=ucol, units=shown),
                  _ch("text", "file_c_unit_text")],
                 choice not in ("split", "text"), ex=info["example"], units=shown, unparsed=unparsed)
    extra: list[dict] = []
    amb = [u for u in names_u if u in _AMBIG]
    if amb:  # «$», «£», «¥» не всегда USD, GBP, JPY: к коду только по выбору; если рядом есть и знак, и его код, спрашиваем обязательно
        both = [u for u in amb if _AMBIG[u] in names_u]
        sign_choice = _aget(ans, f"unit_sign:{name}", "unit_sign")
        pairs = ", ".join(f"{u} → {_AMBIG[u]}" for u in amb)
        extra.append(_issue("unit_sign", name, "file_q_unit_sign_both" if both else "file_q_unit_sign",
                            [_ch("keep", "file_c_sign_keep", ", ".join(amb), signs=", ".join(amb)), _ch("iso", "file_c_sign_iso", pairs, pairs=pairs)],
                            bool(both) and sign_choice not in ("keep", "iso"), signs=", ".join(amb), pairs=pairs))
    if opt.get("unit"):
        t = _decide_core(con, p, i, name, ans, opt, demote)
        have = {x["id"] for x in t["issues"]}
        hints = [x for x in _hint_questions(con, p, i, name, opt, 0.98, clean=info["unparsed_all"] == 0, ans=ans) if x["id"] not in have]  # «-», «н/д»: пустые, как в числовой колонке
        t["issues"] = [iss, *extra, *t["issues"], *hints]
        if t.get("numeric"):
            t["unit"], t["unit_name"], t["unparsed"] = True, ucol, info["unparsed_all"]
            t["bad"] = int(t.get("bad", 0)) + info["unparsed_all"]
        return t
    return {"type": "text", "issues": [iss, *extra], "opt": opt}


def code_like_name(name: str) -> bool:
    return bool(_CODE_NAME.search(name or ""))


def _hint_questions(con, p: dict, i: int, name: str, opt: dict, thr: float, clean: bool, ans: dict | None = None) -> list[dict]:
    """Метки пустоты, скобки, проценты. Применённые по ответу остаются в списке; неприменённые предлагаются, если после ответа колонка станет числом
    (по умолчанию текст, данные не меняются)."""
    out: list[dict] = []
    present = [f for f, k in (("marker", "cmark"), ("paren", "cparen"), ("percent", "cpct")) if p[f"{k}{i}"] or (k == "cparen" and opt.get("unit") and p.get(f"cparen_u{i}"))]
    todo = [f for f in present if not opt.get(f)]
    if todo and not clean:
        hyp = {**opt, **{f: ("number" if f == "percent" else True) for f in todo}}
        nm = _numeric(_col_stats(con, i, hyp), i, thr, "fraction")
        if not (nm["ok"] or nm.get("ambiguous")):
            todo = []
    else:
        todo = []
    ans = ans or {}

    def need(code: str, positive: tuple[str, ...]) -> bool:
        """Вопрос, который объясняет «особые» значения колонки, обязателен, пока на него нет ответа (выбор «текст» тоже ответ): иначе человек отвечает на
        вопрос о потере строк, хотя рядом есть ответ, который строки сохраняет."""
        return _aget(ans, f"{code}:{name}", code) not in (*positive, "text")

    for f in present:
        if f not in todo and not opt.get(f):
            continue
        if f == "marker":
            out.append(_issue("empty_mark", name, "file_q_empty_mark", [_ch("empty", "file_c_empty"), _ch("text", "file_c_text")], need("empty_mark", ("empty",)), n=p[f"cmark{i}"]))
        elif f == "paren":
            out.append(_issue("paren_neg", name, "file_q_paren_neg", [_ch("negative", "file_c_negative", "(1 234,50) = -1234.50"), _ch("text", "file_c_text")],
                              need("paren_neg", ("negative",)), n=p[f"cparen{i}"] or p.get(f"cparen_u{i}", 0)))
        else:
            out.append(_issue("percent", name, "file_q_percent", [_ch("number", "file_c_pct_number", "12"), _ch("fraction", "file_c_pct_fraction", "0.12"), _ch("text", "file_c_text")],
                              need("percent", ("number", "fraction")), n=p[f"cpct{i}"]))
    return out


def _typed_expr(t: dict, i: int) -> str:
    kind = t["type"]
    opt = t.get("opt", {})
    v = _base(i, opt) if t.get("numeric") else f"nullif(trim(c{i}), '')"
    if kind in ("integer", "decimal", "float") and t.get("numeric"):
        nv = _nv(i, t)
        if kind == "integer":
            return f"try_cast({nv} AS BIGINT)"
        if kind == "float":
            return f"try_cast({nv} AS DOUBLE)"
        e = f"try_cast({nv} AS DECIMAL({t['p']},{t['s']}))"
        return f"{e} * 0.01" if opt.get("percent") == "fraction" else e
    if kind == "date":
        if t.get("fmts"):
            return "CAST(coalesce(" + ", ".join(f"try_strptime({v}, '{f}')" for f in t["fmts"]) + ") AS DATE)"
        return f"CAST(try_strptime({v}, '{t['fmt']}') AS DATE)"
    if kind == "datetime":
        return f"try_strptime({v}, '{t['fmt']}')"
    if kind == "boolean":
        return (f"CASE WHEN lower({v}) IN ({','.join(repr(x) for x in _BOOL_T)}) THEN true "
                f"WHEN lower({v}) IN ({','.join(repr(x) for x in _BOOL_F)}) THEN false END")
    return v


def _unique(names: list[str]) -> list[str]:
    out, seen = [], {}
    for i, n in enumerate(names):
        n = re.sub(r"\s+", " ", (n or "").replace("\ufeff", "")).strip() or f"col_{i + 1}"
        k = n.lower()
        seen[k] = seen.get(k, 0) + 1
        out.append(n if seen[k] == 1 else f"{n}_{seen[k]}")
    return out


def _header_names(rows: list[list[str | None]], k: int, ncols: int) -> list[str]:
    names = []
    for i in range(ncols):
        pieces, last = [], None
        for r in rows[:k]:
            p = str(r[i]).strip() if i < len(r) and r[i] is not None else ""
            if p and p != last:
                pieces.append(p)
                last = p
        names.append(" / ".join(pieces))
    return _unique(names)


def _looks_multirow(first: list[list[str | None]], hr: int) -> bool:
    if hr >= len(first):
        return False
    a, b = first[hr - 1], first[hr]
    na, nb = sum(1 for c in a if c not in (None, "")), sum(1 for c in b if c not in (None, ""))
    numeric = re.compile(r"[+-]?[0-9][0-9 .,]*")
    textual = all(not numeric.fullmatch(str(c).strip()) for c in b if c not in (None, ""))
    dup = any(x not in (None, "") and x == y for x, y in zip(a, a[1:], strict=False))
    return nb > 0 and textual and (nb < len(b) or dup) and (na < len(a) or dup or nb < na)


def _guess_header_row(rows: list[list[str | None]]) -> int:
    numeric = re.compile(r"[+-]?[0-9][0-9 .,]*")
    for i, r in enumerate(rows[:12], 1):
        cells = [c for c in r if c not in (None, "")]
        if len(cells) >= 2 and not any(numeric.fullmatch(str(c).strip()) for c in cells):
            return i
    return 1


def _cell(v: Any) -> Any:
    return v if v is None or isinstance(v, (int, float, bool)) else str(v)


_DATELIKE = re.compile(r"[+-]?[0-9][0-9 .,]*%?|[0-9]{1,4}[-./][0-9]{1,2}[-./][0-9]{1,4}")


def _view_id(names: list[str], ncols: int, start: int, hr: int) -> str:
    """Отпечаток вида файла: из чего собраны колонки при этих ответах (число, исходные названия, где начинаются данные). Окно возвращает его в file.import."""
    return hashlib.sha256(json.dumps([hr, start, ncols, names], ensure_ascii=False).encode()).hexdigest()[:16]


def _analyze(con, raw: _Raw, m: dict, ans: dict, decimal: str | None = None, bad_quotes: bool = False, ends_nl: bool | None = None) -> dict:
    """Общая часть для CSV и Excel: шапка, типы по всему файлу, вопросы, предпросмотр."""
    first = raw.head(40)
    if not first:
        raise FileProblem("empty_file")
    issues: list[dict] = []
    req = m.get("headerRow")
    no_header = req == 0 or ans.get("has_header") == "no"
    hrows = int(ans.get("header_rows", 1))
    hr_g = int(req) if req else _guess_header_row(first)  # где была бы шапка, если она есть: по ней же проверяем вопросы о шапке
    k_fields = 0
    if no_header:
        hr, hrows, start = 0, 0, 0
        names = [f"col_{i + 1}" for i in range(raw.ncols)]
    else:
        hr = hr_g
        names = _header_names(first[hr - 1:], hrows, raw.ncols)
        start = hr - 1 + hrows
        hrow = first[hr - 1]
        k_fields = max((j + 1 for j, c in enumerate(hrow) if c is not None), default=0)  # у шапки столько полей, остальные отсутствуют (не пустые)
        if hrows == 1 and 0 < k_fields < raw.ncols and ans.get("header_shift") == "first":
            names = _unique([f"col_{j + 1}" for j in range(raw.ncols - k_fields)] + list(names[:k_fields]))
    hcells = [c for c in first[hr_g - 1] if c not in (None, "")]
    if int(ans.get("header_rows", 1)) == 1 and hcells and all(_DATELIKE.fullmatch(str(c).strip()) for c in hcells):
        ex = "; ".join(str(c) for c in hcells[:3])
        issues.append(_issue("has_header", None, "file_q_has_header", [_ch("yes", "file_c_hdr_yes", ex), _ch("no", "file_c_hdr_no", "col_1, col_2")],
                             ans.get("has_header") not in ("yes", "no") and req != 0, ex=ex))
    raw.data(start)
    total_re = f"regexp_matches({_first_cells(raw.ncols)}, '{_TOTAL}')"
    con.execute("CREATE OR REPLACE TEMP VIEW rawp AS SELECT * FROM rawd" + (f" WHERE NOT {total_re}" if ans.get("totals", "drop") == "drop" else ""))
    opts = _opts_from_answers(names, ans)
    prof = _profile(con, raw.ncols, opts)
    if not no_header and _looks_multirow(first, hr):
        strong = _continues_header(first, hr)
        answered = "header_rows" in ans
        if strong and not answered:
            issues.append(_issue("header_rows", None, "file_q_header_rows_req", [_ch("1", "file_c_rows_1"), _ch("2", "file_c_rows_2"), _ch("3", "file_c_rows_3")], True))
        else:
            issues.append(_issue("header_rows", None, "file_q_header_rows", [_ch("1", "file_c_rows_1"), _ch("2", "file_c_rows_2"), _ch("3", "file_c_rows_3")], False))
    elif "header_rows" in ans and not no_header:
        issues.append(_issue("header_rows", None, "file_q_header_rows", [_ch("1", "file_c_rows_1"), _ch("2", "file_c_rows_2"), _ch("3", "file_c_rows_3")], False))
    types, cols, undemoted = [], [], {}
    for i in range(raw.ncols):
        demote = _aget(ans, f"type_errors:{names[i]}", "type_errors") == "text"
        t = _decide(con, prof, i, names[i], ans, opts[i], demote)
        if demote:  # «оставить текстом»: вопрос остаётся в списке, а сколько значений не подошло, считаем без этого ответа
            undemoted[i] = _decide(con, prof, i, names[i], ans, opts[i], False)
        types.append(t)
    sel = []
    for i, t in enumerate(types):
        if t.get("numeric") and t["type"] == "decimal":
            nv = _nv(i, t)
            ok = f"{nv} ~ '^[+-]?[0-9]+([.][0-9]+)?$'"
            sel += [f"coalesce(max(CASE WHEN {ok} THEN length(coalesce(split_part({nv}, '.', 2), '')) END), 0) AS s{i}",
                    f"coalesce(max(CASE WHEN {ok} THEN length(regexp_replace(split_part({nv}, '.', 1), '[+-]', '')) END), 0) AS ip{i}"]
    if sel:
        cur = con.execute(f"SELECT {', '.join(sel)} FROM rawp")
        sc = dict(zip([d[0] for d in cur.description], cur.fetchone(), strict=True))
        for i, t in enumerate(types):
            if t.get("numeric") and t["type"] == "decimal":
                s_, ip_ = sc[f"s{i}"], sc[f"ip{i}"]
                if ip_ + s_ + (2 if t["opt"].get("percent") == "fraction" else 0) <= 38:
                    t["p"], t["s"] = max(ip_ + s_, 1), s_
                else:
                    t["type"] = "float"
    out: list[dict] = []  # колонки результата: исходные и, где выбрано «число и единица», колонка единицы сразу за числом
    for i, t in enumerate(types):
        out.append({"src": i, "role": "main", "name": names[i]})
        if t.get("unit"):
            out.append({"src": i, "role": "unit", "name": _unique_name(t["unit_name"], [*names, *[e["name"] for e in out]])})
        issues += t["issues"]
    cols = [{"name": e["name"], "type": types[e["src"]]["type"] if e["role"] == "main" else "text", "include": prof[f"ne{e['src']}"] > 0} for e in out]
    tot = con.execute(f"SELECT count(*) FROM rawd WHERE {total_re}").fetchone()[0]
    if prof["n"] == 0:
        raise FileProblem("header_only")
    old_basis = m.get("basis") or {}
    basis: dict[str, int] = {}

    def asked(qid: str, count: int, answer: str | None, ok: tuple[str, ...]) -> bool:
        """Вопрос о потере строк обязателен, пока нет ответа, а при замене файла ещё и когда число таких строк стало другим: старый ответ молча не переносится."""
        basis[qid] = count
        return answer not in ok or (qid in old_basis and old_basis[qid] != count)

    def again(qid: str, count: int):
        return T("file_again", old=old_basis[qid]) if qid in old_basis and old_basis[qid] != count else ""

    for i, t in enumerate(types):
        src = undemoted.get(i, t)
        explained_later = any(x["code"] in _EXPLAINING and x["required"] for x in src["issues"])  # сначала ответ, который сохраняет значения
        if src.get("bad") and not explained_later:
            qid = f"type_errors:{names[i]}"
            req_ = asked(qid, int(src["bad"]), _aget(ans, qid, "type_errors"), ("skip", "text"))
            issues.append(_issue("type_errors", names[i], "file_q_type_errors", [_ch("skip", "file_c_skip_errors"), _ch("text", "file_c_text_keep")], req_,
                                 bad=int(src["bad"]), type=src["type"], again=again(qid, int(src["bad"]))))
    if tot:
        issues.append(_issue("totals", None, "file_q_totals", [_ch("drop", "file_c_drop"), _ch("keep", "file_c_keep")], asked("totals", tot, ans.get("totals"), ("drop", "keep")),
                             n=tot, again=again("totals", tot)))
    if bad_quotes:
        issues.append(_issue("bad_quotes", None, "file_q_bad_quotes", [_ch("continue", "file_c_continue")], asked("bad_quotes", 1, ans.get("bad_quotes"), ("continue",))))
    rej = _reject_count(con)
    if rej:
        lines = _reject_lines(con)
        issues.append(_issue("bad_rows", None, "file_q_bad_rows", [_ch("skip", "file_c_skip_rows")], asked("bad_rows", rej, ans.get("bad_rows"), ("skip",)),
                             rej=rej, again=again("bad_rows", rej), lines=", ".join(map(str, lines)) + ("…" if rej > len(lines) else "")))
    # строки короче шапки: пустые значения меняют среднее и количество, сдвиг колонок не виден
    eff = [i for i in range(raw.ncols) if prof[f"ne{i}"]]
    if eff:
        cond = " OR ".join(f"c{i} IS NULL" for i in eff)
        n_short = con.execute(f"SELECT count(*) FROM rawp WHERE {cond}").fetchone()[0]
        if n_short:
            ex_rows = con.execute(f"SELECT rid - {start}, " + ", ".join(f"coalesce(c{i}, '∅')" for i in range(raw.ncols)) + f" FROM rawp WHERE {cond} ORDER BY rid LIMIT 3").fetchall()
            trunc = ""
            if ends_nl is False and con.execute(f"SELECT count(*) FROM rawp WHERE rid = (SELECT max(rid) FROM rawp) AND ({cond})").fetchone()[0]:
                trunc = T("file_trunc")
            issues.append(_issue("short_rows", None, "file_q_short_rows", [_ch("pad", "file_c_pad"), _ch("skip", "file_c_skip_short")],
                                 asked("short_rows", n_short, ans.get("short_rows"), ("pad", "skip")), n=n_short, again=again("short_rows", n_short),
                                 nums=", ".join(str(r[0]) for r in ex_rows) + ("…" if n_short > 3 else ""),
                                 sample=" | ".join(str(v) for v in ex_rows[0][1:])[:80], trunc=trunc))
    if not no_header and hrows == 1 and 0 < k_fields < raw.ncols and any(prof[f"ne{j}"] for j in range(k_fields, raw.ncols)):
        row1 = next(iter(con.execute("SELECT " + ", ".join(f"coalesce(c{j}, '∅')" for j in range(raw.ncols)) + " FROM rawp ORDER BY rid LIMIT 1").fetchall()), None)
        nm = [str(x).strip() for x in first[hr - 1][:k_fields]]
        extra = raw.ncols - k_fields
        ex_last = ", ".join(f"{n} = {v}" for n, v in zip(nm + [f"col_{j + 1}" for j in range(k_fields, raw.ncols)], row1 or [], strict=False))
        ex_first = ", ".join(f"{n} = {v}" for n, v in zip([f"col_{j + 1}" for j in range(extra)] + nm, row1 or [], strict=False))
        issues.append(_issue("header_shift", None, "file_q_header_shift", [_ch("last", "file_c_shift_last", ex_last), _ch("first", "file_c_shift_first", ex_first)],
                             ans.get("header_shift") not in ("first", "last"), k=k_fields, n=raw.ncols))
    empty_named = [names[j] for j in range(raw.ncols) if prof[f"ne{j}"] == 0 and not names[j].startswith("col_")]
    if empty_named:
        issues.append(_issue("empty_columns", None, "file_note_empty_columns", cols=", ".join(empty_named[:8])))
    last = raw.ncols - 1  # лишний разделитель в конце каждой строки: пустая колонка
    if last >= 1 and prof[f"ne{last}"] == 0 and not no_header and (not first[hr - 1][last] if last < len(first[hr - 1]) else True):
        issues.append(_issue("trailing_delimiter", None, "file_note_trailing", col=names[last]))
    if all(t["type"] == "text" for t in types) and int(ans.get("header_rows", 1)) == 1 and not any(x["code"] == "has_header" for x in issues):
        hit = []
        row_h = first[hr_g - 1]
        for i in range(raw.ncols):
            h = (row_h[i] or "").strip() if i < len(row_h) else ""
            if h and con.execute(f"SELECT count(*) FROM rawp WHERE trim(c{i}) = ?", [h]).fetchone()[0] > (1 if no_header else 0):
                hit.append(h)
        if hit:
            issues.append(_issue("has_header", None, "file_q_has_header_text", [_ch("yes", "file_c_hdr_yes", ", ".join(hit[:3])), _ch("no", "file_c_hdr_no", "col_1, col_2")], False, hit=hit[0]))
    preview, loaded, at = _preview(con, raw, types, names, ans, prof, total_re, start, tot, out)
    decs = {t["dec"] for t in types if t.get("numeric") and t.get("dec")}
    undecided = any(i["code"] == "number_sep" and i["required"] for i in issues)
    decimal = None if undecided or len(decs) > 1 else (next(iter(decs)) if decs else ".")
    return {"hr": hr, "names": names, "types": types, "cols": cols, "issues": issues, "prof": prof, "total": prof["n"], "preview": preview, "start": start,
            "decimal": decimal, "pending": [x for x in issues if x.get("required")], "basis": basis, "view": _view_id([e["name"] for e in out], len(out), start, hr),
            "loaded": loaded, "preview_at": at, "out": out}


def _json_cell(v: Any) -> Any:
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _preview(con, raw: _Raw, types: list[dict], names: list[str], ans: dict, prof: dict, total_re: str, start: int, tot: int, out: list[dict]) -> tuple[list, list, list]:
    """Строки просмотра как написаны и те же строки, как они ЗАГРУЗЯТСЯ при текущих ответах (значения тем же кодом, что и загрузка: ``_typed_expr``).
    В просмотр добавляются строки, о которых идут вопросы («Итого», короткая, плохое значение), если они не попали в первые."""
    n = raw.ncols
    first = [r[0] for r in con.execute(f"SELECT rid FROM rawd ORDER BY rid LIMIT {PREVIEW_ROWS}").fetchall()]
    last = first[-1] if first else 0
    nonempty = " OR ".join(f"nullif(trim(c{i}), '') IS NOT NULL" for i in range(n)) or "false"
    eff = [i for i in range(n) if prof[f"ne{i}"]]
    short_cond = " OR ".join(f"c{i} IS NULL" for i in eff) or "false"
    def src_value(i: int, t: dict) -> str:  # то же, что проверяет загрузка (convert): значение до разбора, с учётом ответов
        return _raw(i, t.get("opt")) if t.get("unit") else (_base(i, t.get("opt", {})) if t.get("numeric") else f"nullif(trim(c{i}), '')")

    bads = {i: f"({src_value(i, t)} IS NOT NULL AND {_typed_expr(t, i)} IS NULL)" for i, t in enumerate(types) if t["type"] != "text" and t.get("bad")}
    extra: list[int] = []

    def add(sql: str) -> None:
        r = con.execute(sql).fetchone()
        if r and r[0] not in extra:
            extra.append(r[0])

    if tot:
        add(f"SELECT rid FROM rawd WHERE {total_re} AND rid > {last} ORDER BY rid LIMIT 1")
    if eff:
        add(f"SELECT rid FROM rawp WHERE ({short_cond}) AND rid > {last} ORDER BY rid LIMIT 1")
    for i, cond in list(bads.items())[:3]:
        add(f"SELECT rid FROM rawp WHERE {cond} AND rid > {last} ORDER BY rid LIMIT 1")
    rids = sorted({*first, *extra[:5]})
    if not rids:
        return [], [], []
    excl = [f"NOT ({nonempty})"]
    if ans.get("totals") == "drop":
        excl.append(f"({total_re})")
    if ans.get("short_rows") == "skip":
        excl.append(f"({short_cond})")
    for i, cond in bads.items():
        if _aget(ans, f"type_errors:{names[i]}", "type_errors") == "skip":
            excl.append(cond)
    typed = []
    for e in out:
        i = e["src"]
        typed.append("NULL" if not prof[f"ne{i}"] else (_typed_expr(types[i], i) if e["role"] == "main" else _unit_parts(i, types[i].get("opt"))[1]))
    flags = [(bads[e["src"]] if e["role"] == "main" and e["src"] in bads else "false") for e in out]  # значение не подошло: показываем как написано
    sel = "rid, " + ", ".join(f"c{i}" for i in range(n)) + ", " + ", ".join(f"{e}" for e in typed) + ", " + ", ".join(flags) + ", (" + " OR ".join(excl) + ") AS excl"
    rows = con.execute(f"SELECT {sel} FROM rawd WHERE rid IN ({','.join(map(str, rids))}) ORDER BY rid").fetchall()
    pending = [any(x.get("required") for x in t["issues"]) for t in types]  # ждёт обязательного ответа: как написано
    preview, loaded, at = [], [], []
    for r in rows:
        rawf = [_cell(c) if c != "" else None for c in r[1:1 + n]]
        rawc = [rawf[e["src"]] for e in out]  # колонка единицы в просмотре показывает ту же ячейку файла
        preview.append(rawc)
        at.append(r[0] - start)
        if r[-1]:
            loaded.append(None)
            continue
        row_out = []
        for k, e in enumerate(out):
            i = e["src"]
            v = r[1 + n + k]
            if not prof[f"ne{i}"]:
                row_out.append(None)
            elif pending[i] or r[1 + n + len(out) + k]:
                row_out.append(rawc[k])
            else:
                row_out.append(_json_cell(v))
        loaded.append(row_out)
    return preview, loaded, at


def _continues_header(first: list[list[str | None]], hr: int) -> bool:
    """Вторая строка похожа на продолжение шапки: над ней повторы названий (объединённая ячейка) или пустые клетки, а сама она из подписей, не из чисел."""
    if hr >= len(first):
        return False
    a, b = first[hr - 1], first[hr]
    dup = any(x not in (None, "") and x == y for x, y in zip(a, a[1:], strict=False))
    gap = any(x in (None, "") and y not in (None, "") for x, y in zip(a, b, strict=False))
    return dup or gap


def _drop_views(con) -> None:
    for v in ("rawp", "rawd"):
        try:
            con.execute(f"DROP VIEW IF EXISTS {v}")
        except Exception:  # noqa: BLE001
            pass
    try:
        con.execute("DROP TABLE IF EXISTS rawn")
    except Exception:  # noqa: BLE001
        pass
    try:
        con.execute("DROP TABLE IF EXISTS reject_errors")
        con.execute("DROP TABLE IF EXISTS reject_scans")
    except Exception:  # noqa: BLE001
        pass


def _rm(p: str) -> None:
    if os.path.dirname(os.path.abspath(p)).endswith("in"):
        return  # сам принятый файл убирает родитель
    try:
        os.remove(p)
    except OSError:
        pass


def _reject_lines(con) -> list[int]:
    try:
        return [r[0] for r in con.execute("SELECT DISTINCT line FROM reject_errors ORDER BY line LIMIT 3").fetchall()]
    except Exception:  # noqa: BLE001
        return []


def _reject_count(con) -> int:
    try:
        return con.execute("SELECT count(DISTINCT (scan_id, line)) FROM reject_errors").fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


def _kind(path: str) -> str:
    with open(path, "rb") as f:
        head = f.read(8)
    ext = os.path.splitext(path)[1].lower()
    if head.startswith(b"PAR1"):
        return "parquet"
    if head.startswith(b"PK\x03\x04"):
        return "xlsx"
    if head.startswith(b"\xd0\xcf\x11\xe0") or ext == ".xls":
        return "xls"
    return "parquet" if ext == ".parquet" else "csv"


def inspect(m: dict, st) -> dict:
    r = _inspect(m, st)
    for iss in r.get("issues", []):
        iss.setdefault("required", False)
        iss.setdefault("id", iss["code"] + (f":{iss['column']}" if iss.get("column") else ""))
    return r


def _inspect(m: dict, st) -> dict:
    kind = m.get("kind") or _kind(m["path"])
    if kind == "xls":
        return {"kind": "xls", "sheets": [], "sheet": None, "headerRow": 1, "columns": [], "preview": [], "rows": None,
                "issues": [{"code": "xls_unsupported", "message": T("file_note_xls")}]}
    if kind == "parquet":
        return _inspect_parquet(m)
    if kind == "xlsx":
        return _inspect_xlsx(m, st)
    return _inspect_csv(m, st)


# --- CSV ------------------------------------------------------------------------------------------------------------------------


def _prepare_csv(m: dict, st, tag: str) -> tuple[str, str, str, dict]:
    picked = (m.get("answers") or {}).get("encoding_guess")  # ответ человека на вопрос о кодировке важнее и найденной, и присланной
    enc = picked or m.get("encoding")
    how = "given"
    if picked:
        how = "guess"  # вопрос остаётся в списке, чтобы человек мог передумать
    elif not enc:
        enc, how = detect_encoding(m["path"])
    if enc == "utf-8":  # уже UTF-8 без BOM: читаем сам файл из рабочей папки (копия сеанса), без второй копии на 1 ГБ
        utf, repl = m["path"], 0
    else:
        utf = os.path.join(st.out_dir, f"{tag}.utf8.csv")
        repl = _transcode(m["path"], enc, utf)
    delim = m.get("delimiter") or detect_delimiter(utf)
    quotes = 0
    with open(utf, "rb") as f:
        while chunk := f.read(1 << 20):
            quotes += chunk.count(b'"')
    with open(utf, "rb") as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(-1, 2)
            ends_nl = f.read(1) in (b"\n", b"\r")
        else:
            ends_nl = True
    return utf, enc, delim, {"encoding": enc, "how": how, "replaced": repl, "bad_quotes": quotes % 2 == 1, "quoted": quotes > 0, "ends_nl": ends_nl}


def _inspect_csv(m: dict, st) -> dict:
    con = parse_con(st)
    utf, enc, delim, meta = _prepare_csv(m, st, f"i{os.getpid()}")
    try:
        raw = _Raw(con, utf, delim, _ncols(utf, delim), meta["quoted"])
        a = _analyze(con, raw, m, m.get("answers") or {}, None, meta["bad_quotes"], meta["ends_nl"])
        decimal = a["decimal"]
        issues = a["issues"]
        if meta["how"] == "guess":
            issues.append({"id": "encoding_guess", "required": False, "code": "encoding_guess", "message": T("file_q_encoding"), "reinspect": True,
                           "choices": [{"id": "cp1251", "label": "Windows-1251"}, {"id": "cp866", "label": "DOS-866"}, {"id": "cp1252", "label": "Windows-1252"}]})
        if meta["replaced"]:
            issues.append({"code": "bad_characters", "message": T("file_note_bad_chars", n=meta["replaced"])})
        return {"kind": "csv", "sheets": [], "sheet": None, "headerRow": a["hr"], "encoding": enc, "delimiter": delim, **({"decimal": decimal} if decimal else {}),
                "columns": a["cols"], "preview": a["preview"], "rows": a["total"], "issues": issues, "headerNames": [a["names"][e["src"]] for e in a["out"]], "view": a["view"], "loaded": a["loaded"], "previewAt": a["preview_at"]}
    finally:
        _drop_views(con)
        _rm(utf)


# --- Excel ----------------------------------------------------------------------------------------------------------------------


def _check_zip(path: str) -> None:
    """Защита от бомб сжатия и объявлений сущностей XML до открытия книги."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise FileProblem("bad_xlsx") from None
    infos = z.infolist()
    if len(infos) > 5000:
        raise FileProblem("xlsx_bomb")
    total = 0
    for zi in infos:
        total += zi.file_size
        if zi.compress_size and zi.file_size / max(zi.compress_size, 1) > MAX_XLSX_RATIO and zi.file_size > 20 * 1024 * 1024:
            raise FileProblem("xlsx_bomb")
        if zi.file_size > 1024**3:
            raise FileProblem("xlsx_bomb")
        if zi.filename.endswith((".xml", ".rels", ".vml")) and zi.file_size:
            with z.open(zi) as f:
                head = f.read(8192)
            if re.search(rb"<!(DOCTYPE|ENTITY)", head, re.I):
                raise FileProblem("xlsx_entities")
    if total > MAX_XLSX_UNPACKED:
        raise FileProblem("xlsx_bomb")


def _xlsx_value(cell) -> str | None:
    import datetime as dt
    from decimal import Decimal

    v = cell.value
    if v is None:
        return None
    nf = getattr(cell, "number_format", "") or ""
    pad = len(nf) if re.fullmatch(r"0{2,}", nf) else 0
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat()
    if isinstance(v, int):
        return str(v).zfill(pad) if pad else str(v)
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v)).zfill(pad) if pad else str(int(v))
        return format(Decimal(repr(v)), "f")
    return str(v).replace("\r\n", "\n")


def _sheet_rows(path: str, sheet: str | None) -> tuple[list[str], str, list[list[str | None]], dict]:
    """Листы, выбранный лист и его строки как текст. Объединённые ячейки раскрываются, формулы дают сохранённое значение."""
    import openpyxl

    _check_zip(path)
    big = os.path.getsize(path) > 30 * 1024 * 1024
    wb = openpyxl.load_workbook(path, data_only=True, read_only=big, keep_links=False)
    extra: dict = {"hidden_sheets": [], "hidden_rows": [], "hidden_cols": [], "merged": 0, "formula_no_value": 0, "big_mode": big}
    try:
        sheets = [ws.title for ws in wb.worksheets]
        extra["hidden_sheets"] = [ws.title for ws in wb.worksheets if getattr(ws, "sheet_state", "visible") != "visible"]
        visible = [s for s in sheets if s not in extra["hidden_sheets"]] or sheets
        name = sheet if sheet in sheets else visible[0]
        ws = wb[name]
        rows: list[list[str | None]] = []
        n_cells = 0
        for r in ws.iter_rows():
            n_cells += len(r)
            if n_cells > MAX_XLSX_CELLS:
                raise FileProblem("xlsx_too_big")
            rows.append([_xlsx_value(c) if hasattr(c, "value") else None for c in r])
        if not big:
            for rng in list(ws.merged_cells.ranges):
                extra["merged"] += 1
                src = rows[rng.min_row - 1][rng.min_col - 1] if rng.min_row - 1 < len(rows) and rng.min_col - 1 < len(rows[rng.min_row - 1]) else None
                for rr in range(rng.min_row, rng.max_row + 1):
                    for cc in range(rng.min_col, rng.max_col + 1):
                        if rr - 1 < len(rows) and cc - 1 < len(rows[rr - 1]) and rows[rr - 1][cc - 1] is None:
                            rows[rr - 1][cc - 1] = src
            extra["hidden_rows"] = sorted(i for i, d in ws.row_dimensions.items() if d.hidden)
            extra["hidden_cols"] = sorted(k for k, d in ws.column_dimensions.items() if d.hidden)
    finally:
        wb.close()
    width = max((len(r) for r in rows), default=0)
    for r in rows:
        r.extend([None] * (width - len(r)))
    while rows and all(c in (None, "") for c in rows[-1]):
        rows.pop()
    if not big:
        wb2 = openpyxl.load_workbook(path, data_only=False, read_only=False, keep_links=False)
        try:
            for r in wb2[name].iter_rows():
                for c in r:
                    if getattr(c, "data_type", "") == "f":
                        rr, cc = c.row - 1, c.column - 1
                        if rr >= len(rows) or cc >= len(rows[rr]) or rows[rr][cc] in (None, ""):
                            extra["formula_no_value"] += 1
        finally:
            wb2.close()
    return sheets, name, rows, extra


def _rows_to_csv(rows: list[list[str | None]], out: str) -> None:
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_MINIMAL)
        for r in rows:
            w.writerow(["" if c is None else c for c in r])


def _inspect_xlsx(m: dict, st) -> dict:
    con = parse_con(st)
    sheets, name, rows, extra = _sheet_rows(m["path"], m.get("sheet"))
    if not rows:
        return {"kind": "xlsx", "sheets": sheets, "sheet": name, "headerRow": 1, "columns": [], "preview": [], "rows": 0,
                "issues": [{"code": "empty_sheet", "message": T("file_note_empty_sheet", name=name)}]}
    csv_path = os.path.join(st.out_dir, f"x{os.getpid()}.csv")
    _rows_to_csv(rows, csv_path)
    try:
        raw = _Raw(con, csv_path, ";", len(rows[0]), True)
        a = _analyze(con, raw, m, m.get("answers") or {}, ".")
        issues = a["issues"]
        if extra["hidden_sheets"]:
            issues.append({"code": "hidden", "message": T("file_note_hidden_sheets", names=", ".join(extra["hidden_sheets"]))})
        if extra["hidden_rows"]:
            issues.append({"code": "hidden", "message": T("file_note_hidden_rows", n=len(extra["hidden_rows"]), first=", ".join(map(str, extra["hidden_rows"][:5])))})
        if extra["hidden_cols"]:
            issues.append({"code": "hidden", "message": T("file_note_hidden_cols", cols=", ".join(extra["hidden_cols"][:8]))})
        if extra["merged"]:
            issues.append({"code": "merged", "message": T("file_note_merged", n=extra["merged"])})
        if extra["formula_no_value"]:
            issues.append({"code": "formula_no_value", "message": T("file_note_formula", n=extra["formula_no_value"])})
        return {"kind": "xlsx", "sheets": sheets, "sheet": name, "headerRow": a["hr"], "columns": a["cols"], "preview": a["preview"],
                "rows": a["total"], "issues": issues, "headerNames": [a["names"][e["src"]] for e in a["out"]], "view": a["view"], "loaded": a["loaded"], "previewAt": a["preview_at"]}
    finally:
        _drop_views(con)
        _rm(csv_path)


# --- Parquet --------------------------------------------------------------------------------------------------------------------


def _pa_kind(t) -> str:
    import pyarrow as pa

    if pa.types.is_integer(t):
        return "integer"
    if pa.types.is_decimal(t):
        return "decimal"
    if pa.types.is_floating(t):
        return "float"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_timestamp(t):
        return "datetime"
    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "text"
    return "other"


def _inspect_parquet(m: dict) -> dict:
    import pyarrow.parquet as pq

    try:
        pf = pq.ParquetFile(m["path"])
    except Exception as e:  # noqa: BLE001
        raise FileProblem("bad_parquet") from None
    cols = [{"name": f.name, "type": _pa_kind(f.type), "include": True} for f in pf.schema_arrow]
    preview = []
    for b in pf.iter_batches(batch_size=PREVIEW_ROWS):
        preview = [[_cell(v) for v in row.values()] for row in b.to_pylist()]
        break
    return {"kind": "parquet", "sheets": [], "sheet": None, "headerRow": 1, "columns": cols, "preview": preview, "rows": pf.metadata.num_rows, "issues": []}


def _convert_parquet(m: dict, out: str) -> dict:
    """Parquet из недоверенного места: читаем и переписываем пачками (проверка всего файла), без чужих метаданных."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    try:
        pf = pq.ParquetFile(m["path"])
    except Exception as e:  # noqa: BLE001
        raise FileProblem("bad_parquet") from None
    src = list(pf.schema_arrow)
    chosen = [c for c in (m.get("columns") or []) if c.get("include", True)]
    if m.get("columns"):
        idx = [i for i, c in enumerate(m["columns"]) if c.get("include", True) and i < len(src)]
        names = [m["columns"][i]["name"] for i in idx]
    else:
        idx, names = list(range(len(src))), [f.name for f in src]
    del chosen
    schema = pa.schema([pa.field(n, src[i].type) for n, i in zip(names, idx, strict=True)])
    n = 0
    with pq.ParquetWriter(out, schema) as w:
        for b in pf.iter_batches(batch_size=65536, columns=[src[i].name for i in idx]):
            w.write_batch(pa.RecordBatch.from_arrays(b.columns, schema=schema))
            n += b.num_rows
    shape = hashlib.sha256(json.dumps([str(f) for f in schema], ensure_ascii=False).encode()).hexdigest()
    return {"rows": n, "errors": 0, "dropped_totals": 0, "empty_rows": 0, "columns": names, "types": [_pa_kind(f.type) for f in schema],
            "shape": "sha256:" + shape, "scanned": n}


# --- преобразование и запись ---------------------------------------------------------------------------------------------------


def _unique_name(n: str, used: list[str]) -> str:
    base = (n or "col").strip() or "col"
    cand, k = base, 1
    low = {u.lower() for u in used}
    while cand.lower() in low:
        k += 1
        cand = f"{base}_{k}"
    return cand


def convert(m: dict, st) -> dict:
    kind = m.get("kind") or _kind(m["path"])
    if kind == "xls":
        raise FileProblem("xls_unsupported")
    out, err_out = m["out_path"], m["errors_path"]
    if kind == "parquet":
        return _convert_parquet(m, out)
    con = parse_con(st)
    ans = m.get("answers") or {}
    cleanup: list[str] = []
    bad_quotes = False
    try:
        if kind == "xlsx":
            _, _, rows, _ = _sheet_rows(m["path"], m.get("sheet"))
            if not rows:
                raise FileProblem("empty_sheet")
            src = os.path.join(st.out_dir, f"c{os.getpid()}.csv")
            _rows_to_csv(rows, src)
            cleanup.append(src)
            delim, decimal, ncols = ";", ".", len(rows[0])
        else:
            src, _enc, delim, _meta = _prepare_csv(m, st, f"c{os.getpid()}")
            bad_quotes = _meta["bad_quotes"]
            cleanup.append(src)
            decimal = m.get("decimal")
            ncols = _ncols(src, delim)
        raw = _Raw(con, src, delim, ncols, True if kind == "xlsx" else _meta["quoted"])
        a = _analyze(con, raw, m, ans, None, bad_quotes, _meta["ends_nl"] if kind != "xlsx" else None)
        if a["pending"]:  # чтение могло бы изменить число или потерять строку: без ответа человека не выполняется
            q = a["pending"][0]
            raise FileProblem("needs_answer", id=q["id"], message=q["message"])
        types, names, start, outl = a["types"], a["names"], a["start"], a["out"]
        mcols = m["columns"]
        if m.get("view"):
            if m["view"] != a["view"]:  # колонки собраны при других ответах: молча по-своему не читаем
                raise FileProblem("conflict")
        elif len(mcols) != len(outl) or any(c["name"] != outl[j]["name"] for j, c in enumerate(mcols)):  # старый путь без отпечатка: названия должны совпасть
            raise FileProblem("conflict")
        if len(mcols) != len(outl):
            raise FileProblem("conflict")
        for j, e in enumerate(outl):
            i = e["src"]
            answered = any(k.split(":", 1)[0] in _COL_ANSWERS and (k.endswith(":" + names[i]) or ":" not in k) for k in ans)
            if e["role"] == "main" and mcols[j].get("type") == "text" and not answered:  # человек сам задал текст; явный ответ по колонке важнее типа в списке
                types[i] = {"type": "text", "issues": [], "opt": {}}
        sel, bad, outnames, hnames, otypes = [], [], [], [], []
        for j, e in enumerate(outl):
            i = e["src"]
            if not mcols[j].get("include", True):
                continue
            t_ = types[i]
            nm = _unique_name(mcols[j]["name"], outnames)
            outnames.append(nm)
            hnames.append(names[i])
            if e["role"] == "unit":
                sel.append(f"{_unit_parts(i, t_.get('opt'))[1]} AS {_ident(nm)}")
                otypes.append("text")
                continue
            v = _raw(i, t_.get("opt")) if t_.get("unit") else (_base(i, t_.get("opt", {})) if t_.get("numeric") else _raw(i))
            expr = _typed_expr(t_, i)
            sel.append(f"{expr} AS {_ident(nm)}")
            otypes.append(t_["type"])
            if t_["type"] != "text":
                bad.append((i, nm, t_["type"], f"({v} IS NOT NULL AND {expr} IS NULL)"))
        if not sel:
            raise FileProblem("no_columns")
        total_re = f"regexp_matches({_first_cells(ncols)}, '{_TOTAL}')"
        drop = f"AND NOT {total_re}" if ans.get("totals", "drop") == "drop" else ""
        nonempty = " OR ".join(f"nullif(trim(c{i}), '') IS NOT NULL" for i in range(ncols))
        any_bad = " OR ".join(b[3] for b in bad) or "false"
        eff = [i for i in range(ncols) if a["prof"][f"ne{i}"]]
        short_cond = " OR ".join(f"c{i} IS NULL" for i in eff) or "false"
        skip_short = ans.get("short_rows") == "skip"
        short_n = con.execute(f"SELECT count(*) FROM rawp WHERE {short_cond}").fetchone()[0] if skip_short else 0
        base = f"FROM rawd WHERE ({nonempty}) {drop}" + (f" AND NOT ({short_cond})" if skip_short else "")
        con.execute(f"COPY (SELECT {', '.join(sel)} {base} AND NOT ({any_bad})) TO '{_q(out)}' (FORMAT parquet)")
        n_good = con.execute(f"SELECT count(*) FROM read_parquet('{_q(out)}')").fetchone()[0]
        n_bad = 0
        if bad:
            col = "CASE " + " ".join(f"WHEN {b[3]} THEN {repr(b[1])}" for b in bad) + " END"
            typ = "CASE " + " ".join(f"WHEN {b[3]} THEN {repr(b[2])}" for b in bad) + " END"
            val = "CASE " + " ".join(f"WHEN {b[3]} THEN c{b[0]}" for b in bad) + " END"
            con.execute(f"COPY (SELECT rid - {start} AS record_no, {col} AS column_name, {val} AS value, "
                        f"{typ} AS expected_type, 'type_mismatch' AS reason {base} AND ({any_bad})) TO '{_q(err_out)}' (FORMAT parquet)")
            n_bad = con.execute(f"SELECT count(*) FROM read_parquet('{_q(err_out)}')").fetchone()[0]
        rej = _reject_count(con)
        dropped = con.execute(f"SELECT count(*) FROM rawd WHERE ({nonempty}) AND {total_re}").fetchone()[0] if drop else 0
        empty = con.execute(f"SELECT count(*) FROM rawd WHERE NOT ({nonempty})").fetchone()[0]
        shape = hashlib.sha256(json.dumps({"sheet": m.get("sheet"), "hr": a["hr"], "names": names, "types": [t["type"] for t in types]}, ensure_ascii=False).encode()).hexdigest()
        return {"rows": n_good, "errors": n_bad, "rejected_lines": rej + (1 if bad_quotes else 0), "dropped_totals": dropped, "empty_rows": empty, "columns": outnames,
                "types": otypes, "shape": "sha256:" + shape, "header_names": hnames, "scanned": a["total"], "basis": a["basis"], "skipped_short": short_n}
    finally:
        _drop_views(con)
        for p in cleanup:
            _rm(p)

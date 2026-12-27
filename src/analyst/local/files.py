"""Файлы как источники (ТЗ 4.7): осмотр, загрузка, замена. Разбор недоверенного файла идёт в изолированном процессе.

Родитель только копирует файл в рабочую папку сеанса процесса и забирает готовый Parquet. Результаты названы так же, как поля
договора окна (``FileInspect``, ``FileImport``): app/src/api/types.ts.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from analyst.contracts import AnalystError, ErrorCode
from analyst.local.executor import LocalExecutor, TableEntry
from analyst.local.runtime import WorkerError
from analyst.text import M

_RU = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"], strict=True))
_INSPECT_KEYS = ("path", "name", "sheets", "sheet", "headerRow", "encoding", "delimiter", "decimal", "columns", "preview", "rows", "issues", "view", "loaded", "previewAt")


def table_name(name: str) -> str:
    """Имя таблицы для SQL из имени источника: латиница, цифры, _ (кириллица транслитерируется)."""
    base = os.path.splitext(name)[0].lower()
    base = "".join(_RU.get(ch, ch) for ch in base)
    base = re.sub(r"[^a-z0-9_]+", "_", base).strip("_") or "file"
    return base if re.match(r"[a-z_]", base) else "t_" + base


def to_m(x: Any) -> Any:
    """Текст из процесса ({key, params}) в ``analyst.text.M``: строка на языке по умолчанию, ключ и параметры сохранены для другого языка."""
    if isinstance(x, dict) and "key" in x and "params" in x:
        return M(x["key"], **{k: to_m(v) for k, v in x["params"].items()})
    if isinstance(x, list):
        return [to_m(v) for v in x]
    return x


def _localize_issues(issues: list[dict]) -> list[dict]:
    for iss in issues:
        iss["message"] = to_m(iss["message"])
        for c in iss.get("choices") or []:
            c["label"] = to_m(c["label"])
            if "example" in c:
                c["example"] = to_m(c["example"])
    return issues


class FileError(AnalystError):
    """Файл нельзя прочитать. ``reason``: ``bad_file`` (повреждён, пустой, не того вида), ``file_missing`` (не найден, это папка, нет доступа) или
    ``conflict`` (вид файла изменился после ответа); ``kind`` — точная причина, подсказка (fix) пишется по ней. Тексты — ``analyst.text.M``."""

    def __init__(self, reason: str, kind: str, **params: Any) -> None:
        super().__init__(ErrorCode.SQL, M(f"file_err_{kind}", **params), M(f"file_fix_{kind}", **params))
        self.reason = reason
        self.kind = kind


_FILE_ERRORS = {  # код процесса -> reason для окна
    "empty_file": "bad_file", "header_only": "bad_file", "empty_sheet": "bad_file", "bad_xlsx": "bad_file", "xlsx_bomb": "bad_file", "xlsx_entities": "bad_file",
    "xlsx_too_big": "bad_file", "bad_parquet": "bad_file", "bad_kind": "bad_file", "xls_unsupported": "bad_file", "no_columns": "bad_file", "conflict": "conflict",
}


class NeedsAnswer(AnalystError):
    """Чтение может изменить число или потерять строку, а ответа человека нет. Для окна: code ``needs_answer``, ``detail`` — id вопроса."""

    reason = "needs_answer"

    def __init__(self, question_id: str, message: str) -> None:
        super().__init__(ErrorCode.NEEDS_HUMAN, message, M("file_fix_needs_answer"))
        self.detail = question_id


@dataclass
class ImportResult:
    entry: TableEntry
    record: dict  # то, что нужно сохранить в sources/<имя>.import.yaml (формат 4.10)
    rows: int
    errors: int
    errors_path: Path | None
    dropped_totals: int
    empty_rows: int


class FileService:
    def __init__(self, executor: LocalExecutor) -> None:
        self._ex = executor

    # --- служебное -------------------------------------------------------------------------------------------------------

    async def _stage(self, path: str | Path) -> Path:
        src = Path(path)
        if src.is_dir():
            raise FileError("file_missing", "is_dir", name=src.name)
        if not src.is_file():
            raise FileError("file_missing", "not_found", name=src.name)
        await self._ex.start()
        dest = self._ex.worker.dirs.in_dir / f"{uuid.uuid4().hex[:10]}{src.suffix.lower()}"  # type: ignore[union-attr]
        try:
            await asyncio.to_thread(shutil.copyfile, src, dest)
        except PermissionError:
            raise FileError("file_missing", "no_access", name=src.name) from None
        return dest

    def _pos(self, p: Path) -> str:
        return str(p).replace("\\", "/")

    def _map_error(self, e: WorkerError) -> AnalystError:
        msg = e.message
        m = re.match(r"\w+: (\w+): (.*)", msg, re.S)
        if m:
            code = m.group(1)
            try:
                data = json.loads(m.group(2))
            except ValueError:
                data = {}
            if code == "needs_answer":
                return NeedsAnswer(str(data.get("id", "")), to_m(data.get("message")))
            if code in _FILE_ERRORS:
                kind = "no_columns" if code == "no_columns" else code
                return FileError(_FILE_ERRORS[code], kind)
            return self._unknown(msg)
        if e.code == "timeout":
            return AnalystError(ErrorCode.TIMEOUT, M("file_err_timeout"), M("file_fix_timeout"), retryable=True)
        if e.code == "memory":
            return AnalystError(ErrorCode.SQL, M("file_err_memory"), M("file_fix_memory"))
        if e.code == "cancelled":
            return AnalystError(ErrorCode.CANCELLED, M("file_err_cancelled"), "")
        if e.code == "worker_died":
            return AnalystError(ErrorCode.INTERNAL, M("file_err_died"), M("file_fix_died"), retryable=True)
        return self._unknown(msg)

    @staticmethod
    def _unknown(msg: str) -> AnalystError:
        """Неизвестный отказ процесса: человеку общий текст, технический в ``detail`` и в журнал (значений из данных в нём нет: тексты ошибок движка чистятся процессом)."""
        logging.getLogger("analyst.local.files").warning("file read failed: %s", msg[:500])
        err = AnalystError(ErrorCode.SQL, M("file_err_unknown"), M("file_fix_unknown"))
        err.detail = msg[:300]  # type: ignore[attr-defined]
        return err

    # --- осмотр ----------------------------------------------------------------------------------------------------------

    async def inspect(self, path: str, *, sheet: str | None = None, headerRow: int | None = None, encoding: str | None = None,
                      delimiter: str | None = None, decimal: str | None = None, answers: dict[str, str] | None = None, timeout: float = 900,
                      basis: dict[str, int] | None = None) -> dict:
        staged = await self._stage(path)
        try:
            res = await self._ex.worker.call("file_inspect", timeout=timeout, path=self._pos(staged), sheet=sheet, headerRow=headerRow,
                                             encoding=encoding, delimiter=delimiter, decimal=decimal, answers=answers or {}, basis=basis or {})
        except WorkerError as e:
            raise self._map_error(e) from None
        finally:
            staged.unlink(missing_ok=True)
        res["path"], res["name"] = str(path), Path(path).name
        res["issues"] = _localize_issues(res.get("issues", []))
        return {k: res[k] for k in _INSPECT_KEYS if k in res}

    # --- загрузка ---------------------------------------------------------------------------------------------------------

    async def import_file(self, spec: dict, *, timeout: float = 1800) -> ImportResult:
        """``spec`` по ``FileImport`` из договора окна. Создаёт местную таблицу; ошибочные строки откладывает в отдельный файл."""
        staged = await self._stage(spec["path"])
        tname = table_name(spec["name"])
        out = self._ex.worker.dirs.out_dir / f"imp_{uuid.uuid4().hex[:8]}.parquet"  # type: ignore[union-attr]
        err = out.with_suffix(".errors.parquet")
        try:
            res = await self._ex.worker.call(
                "file_convert", timeout=timeout, path=self._pos(staged), out_path=self._pos(out), errors_path=self._pos(err), sheet=spec.get("sheet"),
                headerRow=spec.get("headerRow"), encoding=spec.get("encoding"), delimiter=spec.get("delimiter"), decimal=spec.get("decimal"),
                columns=spec["columns"], answers=spec.get("answers") or {}, basis=spec.get("basis") or {}, view=spec.get("view"))
        except WorkerError as e:
            raise self._map_error(e) from None
        finally:
            staged.unlink(missing_ok=True)
        entry = await self._ex.add_table(tname, out, kind="file", move=True)
        errors_path = None
        if err.exists() and res.get("errors"):
            ed = self._ex._project / ".local" / "import_errors"  # noqa: SLF001
            ed.mkdir(parents=True, exist_ok=True)
            errors_path = ed / f"{tname}.errors.parquet"
            shutil.move(str(err), errors_path)
        else:
            with contextlib.suppress(OSError):
                err.unlink()
        record = {
            "format": 1, "file": Path(spec["path"]).name, "shape": res["shape"], "sheet": spec.get("sheet"), "header_row": 1 if spec.get("headerRow") is None else spec["headerRow"],
            "encoding": spec.get("encoding"), "delimiter": spec.get("delimiter"), "decimal": spec.get("decimal"), "answers": spec.get("answers") or {},
            "header_names": res.get("header_names"), "columns": [{"from": h, "name": n, "type": t} for h, n, t in zip(res.get("header_names") or res["columns"], res["columns"], res["types"], strict=False)],
            "table": tname, "answer_basis": res.get("basis") or {},
        }
        return ImportResult(entry, record, res["rows"], res["errors"] + res.get("rejected_lines", 0), errors_path, res["dropped_totals"], res["empty_rows"])

    # --- замена -----------------------------------------------------------------------------------------------------------

    async def replace(self, saved: dict, path: str, *, accept_changes: bool = False) -> tuple[ImportResult | None, list[str]]:
        """Новый файл той же формы читается сохранённым порядком; форма изменилась: возвращаем перечень отличий и ничего не меняем,
        пока человек не примет (``accept_changes=True``)."""
        insp = await self.inspect(path, sheet=saved.get("sheet"), headerRow=saved.get("header_row"), encoding=saved.get("encoding"),
                                  delimiter=saved.get("delimiter"), decimal=saved.get("decimal"), answers=saved.get("answers"), basis=saved.get("answer_basis"))
        diffs = self._differences(saved, insp)
        if diffs and not accept_changes:
            return None, diffs
        cols = []
        for c in insp["columns"]:
            old = next((x for x in saved["columns"] if x["from"] == c["name"]), None)
            cols.append({"name": old["name"] if old else c["name"], "type": old["type"] if old else c["type"], "include": bool(c.get("include", True))})
        spec = {"path": path, "name": saved["table"], "sheet": saved.get("sheet"), "headerRow": saved.get("header_row"), "encoding": saved.get("encoding"),
                "delimiter": saved.get("delimiter"), "decimal": saved.get("decimal"), "columns": cols, "answers": saved.get("answers"), "basis": saved.get("answer_basis"), "view": insp.get("view")}
        res = await self.import_file(spec)
        return res, diffs

    @staticmethod
    def _differences(saved: dict, insp: dict) -> list[str]:
        d: list[str] = []
        names = [c["name"] for c in insp["columns"]]
        old = [c["from"] for c in saved.get("columns", [])]
        if saved.get("sheet") and insp.get("sheet") != saved["sheet"]:
            d.append(M("file_diff_no_sheet", saved=saved["sheet"], got=insp.get("sheet")))
        for n in old:
            if n not in names:
                d.append(M("file_diff_lost_col", name=n))
        for n in names:
            if n not in old:
                d.append(M("file_diff_new_col", name=n))
        if not d and names != old:
            d.append(M("file_diff_order"))
        old_types = {c["from"]: c["type"] for c in saved.get("columns", [])}
        for c in insp["columns"]:
            if c["name"] in old_types and old_types[c["name"]] != c["type"]:
                d.append(M("file_diff_type", name=c["name"], old=old_types[c["name"]], new=c["type"]))
        return d

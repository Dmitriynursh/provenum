"""Сборка находок: ровно 8 на вызов, по одной на каждую проверку этапа 0."""

from __future__ import annotations

from analyst.checks.data_checks import apply_data_checks
from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, ParseFailure, parse_sql
from analyst.checks.text_checks import TEXT_CHECKS
from analyst.text import M
from analyst.contracts import (
    STAGE0_CHECKS,
    CheckRequest,
    CheckState,
    Finding,
    Guard,
    Verdict,
)


def guard_finding(guard: Guard | None, request: CheckRequest) -> Finding:
    """Ч-01: решение Guard, переведённое в находку. Своей защиты здесь нет."""
    if guard is None:
        return Finding(
            "Ч-01",
            CheckState.NOT_CHECKED,
            M("guard_missing"),
        )
    try:
        decision = guard.decide(request.query)
    except Exception as exc:  # noqa: BLE001 - любой сбой защиты = не проверено, не чисто
        return Finding(
            "Ч-01",
            CheckState.NOT_CHECKED,
            M("guard_error", err=type(exc).__name__),
        )
    evidence = {"code": decision.code, "verdict": decision.verdict.value}
    if decision.verdict is Verdict.ALLOW:
        return Finding("Ч-01", CheckState.CLEAN, evidence=evidence)
    detail = decision.message or decision.code
    if decision.verdict is Verdict.DENY:
        return Finding(
            "Ч-01",
            CheckState.BLOCKED,
            M("guard_deny", code=decision.code, detail=detail),
            decision.fix,
            evidence,
        )
    return Finding(
        "Ч-01",
        CheckState.WARNING,
        M("guard_ask", code=decision.code, detail=detail),
        decision.fix or M("fix_guard_ask"),
        evidence,
    )


def apply_unparsed(model: Model, finding: Finding) -> Finding:
    """«Чисто» нельзя, если в запросе есть конструкция, которую проверки не разбирают."""
    if finding.result is CheckState.CLEAN and model.unparsed:
        return Finding(
            finding.id,
            CheckState.NOT_CHECKED,
            M("chk_unparsed", list=list(model.unparsed)),
            M("fix_unparsed"),
        )
    return finding


#: Проверки, которые умеет этот пакет. Контракт отдаёт агенту `STAGE0_CHECKS`; чтобы Ч-10, Ч-14 и Ч-15 попали в
#: паспорт, их нужно добавить в `contracts.STAGE0_CHECKS` (файл ведущего) — `SqlChecker` подхватит сам.
ALL_CHECK_IDS = (*STAGE0_CHECKS, *(i for i in ("Ч-10", "Ч-14", "Ч-15") if i not in STAGE0_CHECKS))


class SqlChecker:
    """Проверки по тексту SQL и знаниям. Реализует протокол Checker.

    `Guard` передаётся снаружи. Проверки по данным (шаг 2) сюда добавляются отдельно.
    """

    def __init__(self, guard: Guard | None = None, ids: tuple[str, ...] | None = None) -> None:
        self._guard = guard
        self._ids = tuple(ids) if ids is not None else tuple(STAGE0_CHECKS)

    async def check(self, request: CheckRequest) -> tuple[Finding, ...]:
        findings, model = self._text(request)
        if model is not None and request.probe is not None:
            try:
                await apply_data_checks(model, request, findings)
            except Exception as exc:  # noqa: BLE001 - сбой доказательства не должен ломать вызов
                for check_id in ("Ч-02", "Ч-04", "Ч-08"):
                    old = findings[check_id]
                    if old.result is not CheckState.CLEAN:
                        continue
                    findings[check_id] = Finding(
                        check_id,
                        CheckState.NOT_CHECKED,
                        M("chk_data_failed", err=type(exc).__name__),
                    )
            for check_id in ("Ч-02", "Ч-04", "Ч-08"):
                findings[check_id] = apply_unparsed(model, findings[check_id])
        return self._ordered(findings)

    def check_text(self, request: CheckRequest) -> tuple[Finding, ...]:
        findings, _model = self._text(request)
        return self._ordered(findings)

    def _ordered(self, findings: dict[str, Finding]) -> tuple[Finding, ...]:
        return tuple(
            findings.get(i) or Finding(i, CheckState.NOT_CHECKED, M("chk_not_run")) for i in self._ids
        )

    def _text(self, request: CheckRequest) -> tuple[dict[str, Finding], Model | None]:
        model: Model | None = None
        findings: dict[str, Finding] = {"Ч-01": guard_finding(self._guard, request)}
        try:
            model = Model(parse_sql(request.query.sql), KnowledgeIndex(request.knowledge))
        except ParseFailure as exc:
            for check_id in TEXT_CHECKS:
                findings[check_id] = Finding(check_id, CheckState.NOT_CHECKED, M("chk_not_parsed", reason=exc.message))
        except Exception as exc:  # noqa: BLE001
            reason = M("chk_not_parsed", reason=M("chk_unreadable", err=type(exc).__name__))
            for check_id in TEXT_CHECKS:
                findings[check_id] = Finding(check_id, CheckState.NOT_CHECKED, reason)
        else:
            for check_id, func in TEXT_CHECKS.items():
                try:
                    findings[check_id] = apply_unparsed(model, func(model, request))
                except Exception as exc:  # noqa: BLE001 - ошибка проверки не должна стать «чисто»
                    findings[check_id] = Finding(
                        check_id,
                        CheckState.NOT_CHECKED,
                        M("chk_internal", err=type(exc).__name__),
                    )
        return findings, model


def check_title(check_id: str) -> M:
    """Название проверки для человека (номер проверки человеку не показывается)."""
    return M("title_c" + check_id.split("-")[-1])

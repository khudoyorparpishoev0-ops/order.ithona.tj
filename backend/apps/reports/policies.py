"""Матрица доступа к отчётам (docs/REPORTS_SPEC.md §1.2). Роль вне списка отчёта получает 404 — как и для
несуществующего кода отчёта. Гриф «К» (confidential): просмотр и экспорт пишутся в аудит, экспорт требует
свежего второго фактора."""
from dataclasses import dataclass

from apps.core.context import current_role


@dataclass(frozen=True)
class ReportDef:
    code: str
    title: str
    roles: tuple
    confidential: bool
    uses_period: bool = True


REPORTS = {r.code: r for r in (
    ReportDef("cash-flow", "Движение денежных средств (Cash Flow, прямой метод)", ("CEO",), True),
    ReportDef("pnl", "Управленческий отчёт о прибылях и убытках", ("CEO",), True),
    ReportDef("balance-sheet", "Управленческий баланс", ("CEO",), True),
    ReportDef("cash-accounts", "Отчёт по кассам", ("CEO", "CASHIER"), True),
    ReportDef("accountable", "Отчёт по подотчётным средствам", ("CEO", "CASHIER", "ACCOUNTANT"), False, False),
    # RBAC_MATRIX: до решения директора отчёт закрыт всем, кроме CEO (строгий вариант; вопрос — в OPEN_QUESTIONS).
    ReportDef("expense-recognition", "Расходы: признано и оплачено", ("CEO",), True, False),
)}

EXPORT_FORMATS = ("XLSX", "PDF")


def allowed(code) -> ReportDef | None:
    report = REPORTS.get(code)
    if report is None or current_role() not in report.roles:
        return None
    return report


def catalogue() -> list[ReportDef]:
    role = current_role()
    return [r for r in REPORTS.values() if role in r.roles]

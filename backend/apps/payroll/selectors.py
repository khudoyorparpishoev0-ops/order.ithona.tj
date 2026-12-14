
"""Чтение зарплаты. Видимость: CEO — всё; бухгалтер — неконфиденциальное; главный инженер — ФИО
производственных сотрудников и свои табели; остальным ролям модуль не существует."""
from collections import defaultdict
from decimal import Decimal

from apps.core.context import current_role, current_user_id

from .models import (
    Employee,
    EmployeeRate,
    PayrollLine,
    PayrollLineProject,
    PayrollSheet,
    SheetStatus,
    Timesheet,
)

ZERO = Decimal("0.00")
ACCRUED = ("APPROVED", "PARTIALLY_PAID", "PAID")
SOURCE_TYPES = ("payroll_sheet", "payroll_advance", "payroll_withholding")


def visible_employees():
    role = current_role()
    qs = Employee.objects.all()
    if role == "CEO":
        return qs
    if role == "ACCOUNTANT":
        return qs.filter(is_confidential=False)
    if role == "CHIEF_ENGINEER":
        return qs.filter(is_confidential=False, department="PRODUCTION", is_active=True)
    return qs.none()


def rate_on(employee_id, on_date):
    """Ставка, действующая на дату (последняя с valid_from ≤ даты); None — ставка не задана."""
    row = EmployeeRate.objects.filter(employee_id=employee_id, valid_from__lte=on_date).order_by("-valid_from").first()
    return row.amount if row else None


def visible_timesheets():
    role = current_role()
    qs = Timesheet.objects.all()
    if role == "CEO":
        return qs
    if role == "ACCOUNTANT":
        return qs.exclude(status="DRAFT")  # только переданные
    if role == "CHIEF_ENGINEER":
        return qs.filter(created_by_id=current_user_id())
    return qs.none()


def visible_sheets():
    role = current_role()
    qs = PayrollSheet.objects.all()
    if role == "CEO":
        return qs
    if role == "ACCOUNTANT":
        return qs.filter(is_confidential=False, created_by_id=current_user_id())
    return qs.none()


def debts():
    """Задолженность по зарплате по сотрудникам (начислено и не выплачено по утверждённым ведомостям)."""
    lines = PayrollLine.objects.filter(sheet__in=visible_sheets().filter(status__in=ACCRUED)).select_related(
        "employee", "sheet")
    out = {}
    for ln in lines:
        if ln.debt <= 0:
            continue
        row = out.setdefault(ln.employee_id, {"employee_id": ln.employee_id, "full_name": ln.employee.full_name,
                                              "debt": ZERO, "sheets": []})
        row["debt"] += ln.debt
        row["sheets"].append({"sheet_id": ln.sheet_id, "number": ln.sheet.number, "period": ln.period,
                              "debt": ln.debt})
    return sorted(out.values(), key=lambda r: r["full_name"])


def labor_occupancy(project_id, budget_item, exclude_request_id=None) -> Decimal:
    """Занятость статьи LABOR начисленной зарплатой (ведомость утверждена)."""
    if budget_item != "LABOR":
        return ZERO
    from apps.payroll.services import _split  # та же разбивка, что в проводке начисления (с премией)

    total = ZERO
    line_ids = PayrollLineProject.unscoped.filter(
        project_id=project_id, line__sheet__status__in=ACCRUED).values_list("line_id", flat=True)
    by_line = defaultdict(list)
    for row in PayrollLineProject.unscoped.filter(line_id__in=list(line_ids)).select_related("line").order_by("id"):
        by_line[row.line_id].append(row)
    for rows in by_line.values():
        line = rows[0].line
        for amount in (line.accrued, line.bonus):
            for pid, part in _split(amount, [(r.project_id, r.amount) for r in rows]):
                if pid == project_id:
                    total += part
    return total


def reversal_guard(entry):
    """Выплата и начисление сторнируются корректировкой вместе с пересчётом ведомости (обработчик владельца);
    остальные проводки зарплаты отдельно не сторнируются."""
    if (entry.source_type or "") not in SOURCE_TYPES:
        return None
    from . import services

    return services.reversal_block_reason(entry)


def director_employee():
    """Карточка сотрудника — самого генерального директора (его зарплата ведётся в модуле director).
    Только для CEO; для остальных ролей — None."""
    if current_role() != "CEO":
        return None
    from django.contrib.auth import get_user_model
    ceo_ids = get_user_model().objects.filter(role="CEO").values_list("pk", flat=True)
    return Employee.objects.filter(user_id__in=list(ceo_ids), is_active=True).order_by("created_at").first()


def period_close_issues(company_id, period_type, start_date, end_date) -> list:
    """WORKFLOWS §9.1 «Ведомости за период утверждены» — месяц/год, предупреждение (не блокирует).
    Не утверждена = DRAFT/SUBMITTED (в т. ч. предварительная ведомость, решение №83)."""
    from apps.ledger.periods import CloseIssue

    if period_type == "DAY":
        return []
    sheets = PayrollSheet.unscoped.filter(company_id=company_id, period__gte=start_date.replace(day=1),
                                          period__lte=end_date,
                                          status__in=(SheetStatus.DRAFT, SheetStatus.SUBMITTED))
    if not sheets.exists():
        return []
    return [CloseIssue("payroll_sheets_not_approved", "Есть неутверждённые зарплатные ведомости за период",
                       sheets.count(), False, tuple(str(pk) for pk in sheets.values_list("pk", flat=True)[:50]))]

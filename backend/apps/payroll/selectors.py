"""Чтение зарплаты. Видимость: CEO — всё; бухгалтер — неконфиденциальное; главный инженер — ФИО
производственных сотрудников и свои табели; остальным ролям модуль не существует."""
from decimal import Decimal

from django.db.models import Sum

from apps.core.context import current_role, current_user_id

from .models import Employee, EmployeeRate, PayrollLine, PayrollLineProject, PayrollSheet, Timesheet

ZERO = Decimal("0.00")
ACCRUED = ("APPROVED", "PARTIALLY_PAID", "PAID")
SOURCE_TYPES = ("payroll_sheet", "payroll_advance")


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
    total = PayrollLineProject.unscoped.filter(project_id=project_id, line__sheet__status__in=ACCRUED).aggregate(
        s=Sum("amount"))["s"]
    return total or ZERO


def reversal_guard(entry):
    if (entry.source_type or "") in SOURCE_TYPES:
        return "Проводки зарплаты общим сторно не исправляются: исправление зарплаты пока не реализовано"
    return None

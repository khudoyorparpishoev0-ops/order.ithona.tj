"""Команды зарплаты. Начисление и выплата — разные проводки; обе идут через ledger/treasury.

Порядок блокировок: ведомость (корневой документ, как заявка) → бюджет (LABOR) → денежный счёт → авансы.
Расчёт ведётся в TJS. Зарплата генерального директора здесь не начисляется (модуль `director`).
"""
import calendar
import datetime as dt
import hashlib
import inspect
import io
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.numbering import next_number
from apps.core.timeutils import business_today
from apps.expenses.models import ExpenseCategory
from apps.identity.models import User
from apps.ledger import services as ledger
from apps.ledger.services import Line
from apps.projects import selectors as project_selectors
from apps.projects import services as project_services
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

from . import selectors
from .models import (
    Employee,
    EmployeeRate,
    PayrollAccrualReversal,
    PayrollAdvance,
    PayrollLine,
    PayrollLineProject,
    PayrollPayout,
    PayrollPayoutReversal,
    PayrollSettings,
    PayrollSheet,
    PayrollSheetEvent,
    PayrollWithholding,
    Timesheet,
    TimesheetImport,
    TimesheetLine,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
SUPPORTED = {"OFFICE": "FIXED_MONTHLY", "PRODUCTION": "DAILY_RATE"}
PAYOUT_KINDS = {"CASHIER": ("OFFICE_CASH",), "ACCOUNTANT": ("ACCOUNTABLE",)}
OFFICE_SALARY_CATEGORY = "OFFICE_SALARY"


def err(code, message, status=422):
    return DomainError(code, message, status=status)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _require(*roles):
    if current_role() not in roles:
        raise not_found()


def _money(value, *, allow_zero=False) -> Decimal:
    if isinstance(value, float):
        raise err("invalid_amount", "float запрещён для денежных сумм")
    value = Decimal(str(value))
    if not value.is_finite() or value != value.quantize(CENT) or value < 0 or (value == 0 and not allow_zero):
        raise err("invalid_amount", "Сумма должна быть положительной, не более двух знаков")
    return value


def _confidential(fn, flag: bool) -> dict:
    """Аргумент is_confidential для проводки конфиденциального сотрудника. Пока сервис книги/казначейства не
    принимает признак, такая проводка не создаётся вовсе: иначе она была бы видна не-CEO в главной книге."""
    if not flag:
        return {}
    if "is_confidential" not in inspect.signature(fn).parameters:
        raise err("confidential_posting_unavailable",
                  "Проводки по конфиденциальным сотрудникам временно недоступны: ждут доработки главной книги", 409)
    return {"is_confidential": True}


def _is_director(emp) -> bool:
    """Сотрудник — сам генеральный директор: его зарплата ведётся в модуле director (2030 → 2060)."""
    return bool(emp.user_id) and User.objects.filter(pk=emp.user_id, role="CEO").exists()


def _period(value: dt.date) -> dt.date:
    if value.day != 1:
        raise err("invalid_period", "Период — первый день месяца")
    return value


def _period_end(period: dt.date) -> dt.date:
    return period.replace(day=calendar.monthrange(period.year, period.month)[1])


def _event(sheet, action, actor_id, data):
    """История ведомости (№83): каждое изменение и решение — неизменяемая запись, видимая с ведомостью."""
    PayrollSheetEvent.unscoped.create(company_id=sheet.company_id, sheet_id=sheet.pk, action=action,
                                      actor_id=actor_id, data=data, is_confidential=sheet.is_confidential)


def _audit(action, obj_type, obj, **data):
    payload = {k: str(v) for k, v in data.items()}
    audit.record(action, object_type=obj_type, object_id=obj.pk, data=payload)
    if obj_type == "payroll_sheet" and current_user_id():
        _event(obj, action, current_user_id(), payload)


# ---------------------------------------------------------------- сотрудники и ставки

@transaction.atomic
def create_employee(data: dict, idempotency_key: str):
    _require("CEO")
    found = Employee.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    user_id = data.get("user_id")
    if user_id:
        user = User.objects.filter(pk=user_id, company_id=current_company_id()).first()
        if user is None:
            raise err("unknown_user", "Пользователь не найден")
        if user.role == "CEO":
            raise err("director_salary_elsewhere", "Зарплата генерального директора ведётся в личных взаиморасчётах")
        if Employee.objects.filter(user_id=user_id).exists():
            raise err("user_already_linked", "Пользователь уже связан с сотрудником", 409)
    emp = Employee.objects.create(
        company_id=current_company_id(), full_name=data["full_name"].strip(), position=data.get("position", ""),
        department=data["department"], pay_scheme=data["pay_scheme"], user_id=user_id,
        is_confidential=bool(data.get("is_confidential", False)), created_by_id=current_user_id(),
        idempotency_key=idempotency_key)
    _audit("payroll.employee_created", "employee", emp, pay_scheme=emp.pay_scheme, department=emp.department)
    return emp, True


@transaction.atomic
def update_employee(employee_id, data: dict):
    _require("CEO")
    emp = Employee.objects.select_for_update().filter(pk=employee_id).first()
    if emp is None:
        raise not_found()
    changed = {}
    for field in ("full_name", "position", "department", "pay_scheme", "is_active", "is_confidential"):
        if field in data and getattr(emp, field) != data[field]:
            changed[field] = (getattr(emp, field), data[field])
            setattr(emp, field, data[field])
    if "is_confidential" in changed and (
            EmployeeRate.objects.filter(employee=emp).exists() or PayrollLine.objects.filter(employee=emp).exists()
            or PayrollAdvance.objects.filter(employee=emp).exists()):
        raise err("confidentiality_locked", "Признак конфиденциальности задаётся до ставок и начислений")
    if changed:
        emp.save()
        _audit("payroll.employee_updated", "employee", emp, **{k: f"{a} -> {b}" for k, (a, b) in changed.items()})
    return emp


@transaction.atomic
def set_rate(employee_id, valid_from: dt.date, amount):
    """Новая ставка с даты. Прежние ставки не изменяются; ставку на ту же дату задать повторно нельзя."""
    _require("CEO")
    emp = Employee.objects.select_for_update().filter(pk=employee_id).first()
    if emp is None:
        raise not_found()
    amount = _money(amount)
    if EmployeeRate.objects.filter(employee=emp, valid_from=valid_from).exists():
        raise err("rate_already_set", "Ставка на эту дату уже задана; история ставок не изменяется", 409)
    if PayrollLine.objects.filter(employee=emp, period__gte=valid_from.replace(day=1)).exclude(
            sheet__status="DRAFT").exists():
        raise err("rate_period_accrued", "За этот период зарплата уже передана на утверждение или начислена")
    rate = EmployeeRate.objects.create(company_id=emp.company_id, employee=emp, valid_from=valid_from,
                                       amount=amount, is_confidential=emp.is_confidential,
                                       set_by_id=current_user_id())
    _audit("payroll.rate_set", "employee", emp, valid_from=valid_from, amount=amount)
    return rate


# ---------------------------------------------------------------- табели

def _check_timesheet_lines(period: dt.date, lines: list[dict]):
    if not lines:
        raise err("empty_timesheet", "В табеле нет строк")
    end = _period_end(period)
    per_day = defaultdict(lambda: ZERO)
    seen = set()
    employees = {e.pk: e for e in Employee.objects.filter(pk__in={ln["employee_id"] for ln in lines},
                                                         is_confidential=False)}
    for ln in lines:
        emp = employees.get(ln["employee_id"])
        if emp is None or emp.department != "PRODUCTION" or not emp.is_active:
            raise err("unknown_employee", "Сотрудник не найден среди производственных")
        if not (period <= ln["date"] <= end):
            raise err("date_outside_period", "Дата строки вне периода табеля")
        if project_selectors.get_project(ln["project_id"]) is None:
            raise err("unknown_project", "Объект не найден")
        days = Decimal(str(ln["days"]))
        if days <= 0 or days > 1 or days != days.quantize(CENT):
            raise err("invalid_days", "Дни в строке: больше 0 и не больше 1")
        k = (ln["employee_id"], ln["date"], ln["project_id"])
        if k in seen:
            raise err("duplicate_line", "Повтор строки: сотрудник, дата и объект")
        seen.add(k)
        per_day[k[:2]] += days
        if per_day[k[:2]] > 1:
            raise err("day_overbooked", "За один день сотруднику нельзя поставить больше одного дня")


def _write_lines(ts: Timesheet, lines: list[dict]):
    ts.lines.all().delete()
    TimesheetLine.objects.bulk_create([
        TimesheetLine(company_id=ts.company_id, timesheet=ts, employee_id=ln["employee_id"], work_date=ln["date"],
                      project_id=ln["project_id"], days=Decimal(str(ln["days"]))) for ln in lines])


@transaction.atomic
def create_timesheet(data: dict, idempotency_key: str):
    _require("CHIEF_ENGINEER")
    found = Timesheet.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    period = _period(data["period"])
    _check_timesheet_lines(period, data["lines"])
    ts = Timesheet.objects.create(company_id=current_company_id(), period=period, created_by_id=current_user_id(),
                                  idempotency_key=idempotency_key)
    _write_lines(ts, data["lines"])
    _audit("payroll.timesheet_created", "timesheet", ts, period=period)
    return ts, True


def _own_timesheet(timesheet_id):
    ts = selectors.visible_timesheets().select_for_update().filter(pk=timesheet_id).first()
    if ts is None:
        raise not_found()
    return ts


@transaction.atomic
def update_timesheet(timesheet_id, lines: list[dict]):
    _require("CHIEF_ENGINEER")
    ts = _own_timesheet(timesheet_id)
    if ts.status not in ("DRAFT", "RETURNED"):
        raise err("timesheet_locked", "Табель правится только в черновике или после возврата", 409)
    _check_timesheet_lines(ts.period, lines)
    _write_lines(ts, lines)
    return ts


@transaction.atomic
def submit_timesheet(timesheet_id):
    _require("CHIEF_ENGINEER")
    ts = _own_timesheet(timesheet_id)
    if ts.status == "SUBMITTED":
        return ts
    if ts.status not in ("DRAFT", "RETURNED"):
        raise err("invalid_status", "Табель уже принят к расчёту", 409)
    if not ts.lines.exists():
        raise err("empty_timesheet", "В табеле нет строк")
    ts.status, ts.submitted_at, ts.return_comment = "SUBMITTED", timezone.now(), ""
    ts.save()
    _audit("payroll.timesheet_submitted", "timesheet", ts)
    return ts


@transaction.atomic
def return_timesheet(timesheet_id, comment: str):
    _require("ACCOUNTANT", "CEO")
    ts = _own_timesheet(timesheet_id)
    if not (comment or "").strip():
        raise err("comment_required", "Укажите замечания")
    if ts.status == "ACCEPTED" and ts.sheet_id:
        raise err("timesheet_in_sheet", "Табель уже вошёл в ведомость", 409)
    if ts.status not in ("SUBMITTED", "ACCEPTED"):
        raise err("invalid_status", "Вернуть можно только переданный табель", 409)
    ts.status, ts.return_comment, ts.accepted_by_id, ts.accepted_at = "RETURNED", comment.strip(), None, None
    ts.save()
    _audit("payroll.timesheet_returned", "timesheet", ts, comment=comment.strip())
    return ts


@transaction.atomic
def accept_timesheet(timesheet_id):
    _require("ACCOUNTANT")
    ts = _own_timesheet(timesheet_id)
    if ts.status == "ACCEPTED":
        return ts
    if ts.status != "SUBMITTED":
        raise err("invalid_status", "Принять можно только переданный табель", 409)
    ts.status, ts.accepted_by_id, ts.accepted_at = "ACCEPTED", current_user_id(), timezone.now()
    ts.save()
    _audit("payroll.timesheet_accepted", "timesheet", ts)
    return ts


# ---------------------------------------------------------------- ведомости

def _sheet(sheet_id, *, for_payout=False):
    qs = PayrollSheet.objects.all() if for_payout else selectors.visible_sheets()
    sheet = qs.select_for_update().filter(pk=sheet_id).first()
    if sheet is None or (sheet.is_confidential and current_role() != "CEO"):
        raise not_found()
    return sheet


def _compute_rows(period, scope, confidential, sheet=None):
    """Расчёт строк ведомости: офис — по окладам, производство — по табелям и ставке на дату работы.
    Возвращает (rows, skipped, timesheets); rows: (сотрудник, дни, начислено, {проект: (дни, сумма)})."""
    end = _period_end(period)
    skipped, rows = [], []  # rows: (employee, days, accrued, {project_id: (days, amount)})
    taken = set(PayrollLine.objects.filter(period=period).exclude(sheet=sheet).values_list("employee_id", flat=True))
    employees = Employee.objects.filter(department=scope, is_active=True, is_confidential=confidential)
    timesheets = []
    if scope == "OFFICE":
        for emp in employees:
            if emp.pk in taken:
                continue
            if _is_director(emp):
                skipped.append({"employee_id": emp.pk, "reason": "director_salary_separate"})
                continue
            if emp.pay_scheme != SUPPORTED[scope]:
                skipped.append({"employee_id": emp.pk, "reason": "pay_scheme_not_supported"})
                continue
            rate = selectors.rate_on(emp.pk, end)
            if rate is None:
                skipped.append({"employee_id": emp.pk, "reason": "rate_not_set"})
                continue
            rows.append((emp, ZERO, rate, {}))
    else:
        if confidential:
            raise err("not_supported", "Конфиденциальная ведомость формируется только по офису")
        # №83: предварительная ведомость считается и по переданным табелям; окончательная — только по принятым
        # (проверяет approve_sheet). Табель другой ведомости повторно не используется.
        timesheets = list(Timesheet.objects.select_for_update().filter(
            Q(sheet__isnull=True) | Q(sheet=sheet), period=period, status__in=("SUBMITTED", "ACCEPTED")))
        by_emp = defaultdict(lambda: defaultdict(lambda: [ZERO, ZERO]))
        emp_map = {e.pk: e for e in employees}
        bad = {}
        for ln in TimesheetLine.objects.filter(timesheet__in=timesheets).order_by("work_date"):
            emp = emp_map.get(ln.employee_id)
            if emp is None or ln.employee_id in taken:
                bad.setdefault(ln.employee_id, "already_in_sheet" if ln.employee_id in taken else "not_active")
                continue
            if _is_director(emp):
                bad[emp.pk] = "director_salary_separate"
                continue
            if emp.pay_scheme != SUPPORTED[scope]:
                bad[emp.pk] = "pay_scheme_not_supported"
                continue
            rate = selectors.rate_on(emp.pk, ln.work_date)  # ставка на дату работы — история ставок
            if rate is None:
                bad[emp.pk] = "rate_not_set"
                continue
            cell = by_emp[emp.pk][ln.project_id]
            cell[0] += ln.days
            cell[1] += (rate * ln.days).quantize(CENT, rounding=ROUND_HALF_UP)
        for emp_id, reason in bad.items():
            by_emp.pop(emp_id, None)
            skipped.append({"employee_id": emp_id, "reason": reason})
        for emp_id, projects in by_emp.items():
            rows.append((emp_map[emp_id], sum(c[0] for c in projects.values()),
                         sum(c[1] for c in projects.values()), {p: tuple(c) for p, c in projects.items()}))
    return rows, skipped, timesheets


@transaction.atomic
def create_sheet(data: dict, idempotency_key: str):
    """Формирует ведомость: офис — по окладам, производство — по принятым табелям и ставке на дату работы.

    Возвращает (ведомость, создана, пропущенные): сотрудники без ставки или с неподдерживаемым способом оплаты
    в ведомость не попадают и перечисляются явно.
    """
    _require("ACCOUNTANT", "CEO")
    found = PayrollSheet.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False, []
    period, scope = _period(data["period"]), data["scope"]
    confidential = bool(data.get("confidential", False))
    if confidential and current_role() != "CEO":
        raise not_found()
    company_id = current_company_id()
    end = _period_end(period)
    rows, skipped, timesheets = _compute_rows(period, scope, confidential)
    if not rows:
        raise err("nothing_to_accrue", "Нет начислений за период: нет принятых табелей или ставок")
    sheet = PayrollSheet.objects.create(
        company_id=company_id, number=next_number("payroll_sheet"), period=period, scope=scope,
        is_preliminary=business_today() <= end, is_confidential=confidential, created_by_id=current_user_id(),
        idempotency_key=idempotency_key)
    try:
        with transaction.atomic():
            for emp, days, accrued, projects in rows:
                line = PayrollLine.objects.create(
                    company_id=company_id, sheet=sheet, employee=emp, period=period, pay_scheme=emp.pay_scheme,
                    days=days, accrued=accrued, is_confidential=confidential)
                PayrollLineProject.objects.bulk_create([
                    PayrollLineProject(company_id=company_id, line=line, project_id=pid, days=d, amount=a,
                                       is_confidential=confidential) for pid, (d, a) in projects.items()])
    except IntegrityError as exc:
        raise err("already_accrued", "Сотруднику уже начислено за этот период", 409) from exc
    for ts in timesheets:
        ts.sheet = sheet
        ts.save(update_fields=["sheet"])
    _audit("payroll.sheet_created", "payroll_sheet", sheet, period=period, scope=scope, lines=len(rows),
           preliminary=sheet.is_preliminary)
    return sheet, True, skipped


def _line_snapshot(lines):
    return sorted((str(ln.employee_id), f"{ln.days:.2f}", f"{ln.accrued:.2f}",
                   tuple(sorted((str(p.project_id), f"{p.days:.2f}", f"{p.amount:.2f}") for p in ln.projects.all())))
                  for ln in lines)


def _rows_snapshot(rows):
    return sorted((str(emp.pk), f"{days:.2f}", f"{accrued:.2f}",
                   tuple(sorted((str(pid), f"{d:.2f}", f"{a:.2f}") for pid, (d, a) in projects.items())))
                  for emp, days, accrued, projects in rows)


@transaction.atomic
def refresh_sheet(sheet_id):
    """Пересчёт черновика ведомости по текущим табелям и ставкам (№83): предварительная ведомость перед
    окончательным утверждением приводится к фактическому табелю. Премии и удержания строк сохраняются."""
    _require("ACCOUNTANT", "CEO")
    sheet = _sheet(sheet_id)
    if sheet.status != "DRAFT":
        raise err("sheet_locked", "Пересчитывается только черновик ведомости", 409)
    company_id = sheet.company_id
    rows, skipped, timesheets = _compute_rows(sheet.period, sheet.scope, sheet.is_confidential, sheet)
    if not rows:
        raise err("nothing_to_accrue", "Нет начислений за период: нет табелей или ставок")
    before = _line_snapshot(sheet.lines.prefetch_related("projects"))
    keep = {ln.employee_id: ln for ln in sheet.lines.select_for_update()}
    fresh = {emp.pk for emp, *_ in rows}
    for emp_id, ln in keep.items():
        if emp_id not in fresh:
            if ln.bonus > 0 or ln.deduction > 0:
                raise err("line_has_adjustments", "У сотрудника, выбывшего из расчёта, есть премия или удержание: "
                                                  "обнулите их перед пересчётом", 409)
            ln.projects.all().delete()
            ln.delete()
    try:
        with transaction.atomic():
            for emp, days, accrued, projects in rows:
                ln = keep.get(emp.pk)
                if ln is None:
                    ln = PayrollLine.objects.create(
                        company_id=company_id, sheet=sheet, employee=emp, period=sheet.period,
                        pay_scheme=emp.pay_scheme, days=days, accrued=accrued, is_confidential=sheet.is_confidential)
                else:
                    if ln.deduction > accrued + ln.bonus:
                        raise err("deduction_exceeds_accrued", "Удержание больше пересчитанного начисления")
                    ln.days, ln.accrued, ln.pay_scheme = days, accrued, emp.pay_scheme
                    ln.save(update_fields=["days", "accrued", "pay_scheme"])
                    ln.projects.all().delete()
                PayrollLineProject.objects.bulk_create([
                    PayrollLineProject(company_id=company_id, line=ln, project_id=pid, days=d, amount=a,
                                       is_confidential=sheet.is_confidential) for pid, (d, a) in projects.items()])
    except IntegrityError as exc:
        raise err("already_accrued", "Сотруднику уже начислено за этот период", 409) from exc
    Timesheet.objects.filter(sheet=sheet).exclude(pk__in=[t.pk for t in timesheets]).update(sheet=None)
    for ts in timesheets:
        if ts.sheet_id != sheet.pk:
            ts.sheet = sheet
            ts.save(update_fields=["sheet"])
    sheet.is_preliminary = business_today() <= _period_end(sheet.period)
    sheet.save(update_fields=["is_preliminary"])
    after = _line_snapshot(sheet.lines.prefetch_related("projects"))
    _audit("payroll.sheet_refreshed", "payroll_sheet", sheet, changed=before != after, lines=len(rows),
           preliminary=sheet.is_preliminary)
    return sheet, skipped


def final_approval_blockers(sheet) -> list[str]:
    """Почему ведомость нельзя утвердить окончательно (№83): период не окончен, табели не приняты,
    строки не соответствуют текущим табелям и ставкам (нужен пересчёт)."""
    reasons = []
    if business_today() <= _period_end(sheet.period):
        reasons.append("period_not_finished")
    if sheet.scope == "PRODUCTION":
        pending = Timesheet.objects.filter(period=sheet.period).exclude(status="ACCEPTED")
        if pending.filter(Q(sheet=sheet) | Q(sheet__isnull=True, status="SUBMITTED")).exists():
            reasons.append("timesheets_not_accepted")
    rows, _, _ = _compute_rows(sheet.period, sheet.scope, sheet.is_confidential, sheet)
    if _rows_snapshot(rows) != _line_snapshot(sheet.lines.prefetch_related("projects")):
        reasons.append("sheet_outdated")
    return reasons


@transaction.atomic
def update_line(sheet_id, line_id, data: dict):
    """Премия и утверждённое удержание — только в черновике ведомости."""
    _require("ACCOUNTANT", "CEO")
    sheet = _sheet(sheet_id)
    if sheet.status != "DRAFT":
        raise err("sheet_locked", "Ведомость правится только в черновике", 409)
    line = PayrollLine.objects.filter(sheet=sheet, pk=line_id).first()
    if line is None:
        raise not_found()
    if "bonus" in data:
        line.bonus = _money(data["bonus"], allow_zero=True)
    if "deduction" in data:
        line.deduction = _money(data["deduction"], allow_zero=True)
        line.deduction_kind = data.get("deduction_kind") or ""
        line.deduction_reason = (data.get("deduction_reason") or "").strip()
        if line.deduction > 0 and (line.deduction_kind not in ("THIRD_PARTY", "OTHER") or not line.deduction_reason):
            raise err("deduction_basis_required", "Для удержания укажите вид и основание")
        if line.deduction == 0:
            line.deduction_kind = line.deduction_reason = ""
    if line.deduction > line.accrued + line.bonus:
        raise err("deduction_exceeds_accrued", "Удержание больше начисленного")
    line.save()
    _audit("payroll.line_updated", "payroll_sheet", sheet, line=line.pk, bonus=line.bonus, deduction=line.deduction)
    return line


@transaction.atomic
def submit_sheet(sheet_id):
    _require("ACCOUNTANT", "CEO")
    sheet = _sheet(sheet_id)
    if sheet.status == "SUBMITTED":
        return sheet
    if sheet.status != "DRAFT":
        raise err("invalid_status", "Ведомость уже утверждена", 409)
    sheet.status, sheet.submitted_at, sheet.return_comment = "SUBMITTED", timezone.now(), ""
    sheet.save()
    _audit("payroll.sheet_submitted", "payroll_sheet", sheet)
    return sheet


@transaction.atomic
def return_sheet(sheet_id, comment: str):
    _require("CEO")
    sheet = _sheet(sheet_id)
    if not (comment or "").strip():
        raise err("comment_required", "Укажите замечания")
    if sheet.status != "SUBMITTED":
        raise err("invalid_status", "Вернуть можно только ведомость на утверждении", 409)
    sheet.status, sheet.return_comment = "DRAFT", comment.strip()
    sheet.save()
    _audit("payroll.sheet_returned", "payroll_sheet", sheet, comment=comment.strip())
    return sheet


def _split(total: Decimal, weights: list[tuple]) -> list[tuple]:
    """Делит сумму пропорционально весам; остаток округления — на последнюю часть."""
    whole = sum(w for _, w in weights)
    out, left = [], total
    for i, (key, w) in enumerate(weights):
        part = left if i == len(weights) - 1 else (total * w / whole).quantize(CENT, rounding=ROUND_HALF_UP)
        out.append((key, part))
        left -= part
    return out


@transaction.atomic
def approve_sheet(sheet_id, *, allow_budget_overrun=False):
    """Утверждение директором = начисление: Дт 5020 (проект, LABOR) / 6020 (категория) — Кт 2030 по сотруднику.

    В той же транзакции: премии, утверждённые удержания, зачёт ранее выданных авансов (Дт 2030 / Кт 1220).
    Деньги здесь не движутся — выплата отдельной командой.
    """
    _require("CEO")
    sheet = _sheet(sheet_id)
    if sheet.status in selectors.ACCRUED:
        return sheet  # повторное утверждение ничего не начисляет
    if sheet.status != "SUBMITTED":
        raise err("invalid_status", "Утвердить можно только ведомость на утверждении", 409)
    blockers = final_approval_blockers(sheet)
    if blockers:
        raise DomainError("final_approval_blocked", "Окончательное утверждение невозможно: предварительная ведомость",
                          status=409, details={"reasons": blockers})
    sheet.is_preliminary = False
    company_id, uid = sheet.company_id, current_user_id()
    lines = list(sheet.lines.select_related("employee").prefetch_related("projects").order_by("employee_id"))
    end = _period_end(sheet.period)
    today = business_today()
    entry_date = min(end, today)
    if ledger.is_period_closed(company_id, entry_date):
        entry_date = today  # период закрыт — проводка в текущем открытом, фактическая дата сохраняется
    production = sheet.scope == "PRODUCTION"
    category_id = None
    if production:
        per_project = defaultdict(lambda: ZERO)
        for ln in lines:
            weights = [(p.project_id, p.amount) for p in ln.projects.all()]
            for amount in (ln.accrued, ln.bonus):  # то же деление, что в проводках начисления и премии
                for pid, part in _split(amount, weights):
                    per_project[pid] += part
        overrun = False
        for pid in sorted(per_project):  # единый порядок блокировки бюджетов
            check = project_services.check_budget(pid, "LABOR", per_project[pid])
            if check.overrun > 0:
                overrun = True
                if not allow_budget_overrun:
                    raise DomainError("budget_exceeded", "Начисление превышает бюджет статьи «Оплата труда»",
                                      status=422, details={"project_id": str(pid), "overrun": f"{check.overrun:.2f}"})
        sheet.budget_overrun = overrun
    else:
        cat = ExpenseCategory.objects.filter(code=OFFICE_SALARY_CATEGORY).first()
        if cat is None:
            raise err("category_missing", "Нет категории расходов «Зарплата офиса»")
        category_id = cat.pk

    def expense_lines(ln, amount):
        if amount <= 0:
            return []
        if not production:
            return [Line("6020", "DEBIT", amount, employee_id=ln.employee_id, expense_category_id=category_id)]
        return [Line("5020", "DEBIT", part, employee_id=ln.employee_id, project_id=pid, budget_item="LABOR")
                for pid, part in _split(amount, [(p.project_id, p.amount) for p in ln.projects.all()]) if part > 0]

    def post(op, suffix, entry_lines):
        if not entry_lines:
            return None
        return ledger.post_entry(
            company_id=company_id, actor_id=uid, operation_type=op, entry_date=entry_date, fact_date=end,
            lines=entry_lines, idempotency_key=_entry_key(sheet, suffix), approved_by_id=uid,
            source_type="payroll_sheet", source_id=sheet.pk,
            description=f"Ведомость №{sheet.number} за {sheet.period:%m.%Y}",
            **_confidential(ledger.post_entry, sheet.is_confidential))

    accrual, bonus, deduct, offset = [], [], [], []
    advances = defaultdict(list)
    for adv in PayrollAdvance.objects.select_for_update().filter(
            employee_id__in=[ln.employee_id for ln in lines]).order_by("paid_on", "created_at"):
        if adv.amount > adv.offset_total:
            advances[adv.employee_id].append(adv)
    for ln in lines:
        emp = ln.employee_id
        accrual += expense_lines(ln, ln.accrued)
        if ln.accrued > 0:
            accrual.append(Line("2030", "CREDIT", ln.accrued, employee_id=emp))
        if ln.bonus > 0:
            bonus += expense_lines(ln, ln.bonus)
            bonus.append(Line("2030", "CREDIT", ln.bonus, employee_id=emp))
        if ln.deduction > 0:
            deduct.append(Line("2030", "DEBIT", ln.deduction, employee_id=emp))
            deduct.append(Line("2070" if ln.deduction_kind == "THIRD_PARTY" else "4020", "CREDIT", ln.deduction,
                               employee_id=emp))
        left = ln.accrued + ln.bonus - ln.deduction
        used = ZERO
        for adv in advances[emp]:
            part = min(adv.amount - adv.offset_total, left - used)
            if part <= 0:
                break
            adv.offset_total += part
            adv.save(update_fields=["offset_total"])
            used += part
        if used > 0:
            ln.advance_offset = used
            ln.save(update_fields=["advance_offset"])
            offset += [Line("2030", "DEBIT", used, employee_id=emp), Line("1220", "CREDIT", used, employee_id=emp)]
    sheet.accrual_entry = post("PAYROLL_ACCRUE_PROD" if production else "PAYROLL_ACCRUE_OFFICE", "accrue", accrual)
    sheet.bonus_entry = post("PAYROLL_BONUS", "bonus", bonus)
    sheet.deduction_entry = post("PAYROLL_DEDUCT", "deduct", deduct)
    sheet.offset_entry = post("PAYROLL_ADVANCE_OFFSET", "offset", offset)
    sheet.approved_by_id, sheet.approved_at = uid, timezone.now()
    sheet.status = _paid_status(sheet, lines)
    sheet.save()
    _audit("payroll.sheet_approved", "payroll_sheet", sheet, accrued=sum(ln.accrued + ln.bonus for ln in lines),
           budget_overrun=sheet.budget_overrun)
    return sheet


def _entry_key(sheet, suffix: str) -> str:
    """Ключ проводки начисления. После отмены начисления корректировкой круг растёт — новое начисление
    получает новый ключ, старые проводки остаются в книге сторнированными."""
    if sheet.accrual_round:
        return f"payroll:{sheet.pk}:r{sheet.accrual_round}:{suffix}"
    return f"payroll:{sheet.pk}:{suffix}"


def _paid_status(sheet, lines) -> str:
    if all(ln.debt <= 0 for ln in lines):
        # всё закрыто зачётом авансов и удержаниями либо выплатами
        return "PAID" if any(ln.paid > 0 or ln.advance_offset > 0 or ln.deduction > 0 for ln in lines) else "APPROVED"
    return "PARTIALLY_PAID" if any(ln.paid > 0 for ln in lines) else "APPROVED"


@transaction.atomic
def pay_out(sheet_id, data: dict, idempotency_key: str):
    """Выплата по утверждённой ведомости (частичная допустима): Дт 2030 / Кт деньги по каждому сотруднику.

    Сумма по строке не может превысить остаток задолженности — повторная выплата отклоняется.
    """
    _require("CEO", "CASHIER", "ACCOUNTANT")
    sheet = _sheet(sheet_id, for_payout=True)
    done = list(PayrollPayout.objects.filter(sheet=sheet, batch_key=idempotency_key))
    if done:
        return sheet, done, False
    if sheet.status not in ("APPROVED", "PARTIALLY_PAID"):
        raise err("invalid_status", "Выплата возможна только по утверждённой и не полностью выплаченной ведомости",
                  409)
    role, company_id, uid = current_role(), sheet.company_id, current_user_id()
    account = treasury_selectors.get_account(company_id, uid, data["money_account_id"])
    if role in PAYOUT_KINDS and account.kind not in PAYOUT_KINDS[role]:
        raise err("invalid_account", "С этого счёта вы зарплату не выплачиваете")
    if account.currency != "TJS":
        raise err("currency_mismatch", "Зарплата выплачивается в сомони")
    paid_on = data.get("paid_on") or business_today()
    if paid_on > business_today():
        raise err("invalid_date", "Дата выплаты не может быть в будущем")
    items = data["lines"]
    if not items or len({i["employee_id"] for i in items}) != len(items):
        raise err("invalid_lines", "Строки выплаты: по одной на сотрудника")
    treasury.lock_accounts(company_id, [account.pk])  # канон §1.5: денежный счёт — до строк ведомости
    by_emp = {ln.employee_id: ln for ln in sheet.lines.select_for_update()}
    payouts = []
    for item in sorted(items, key=lambda i: str(i["employee_id"])):
        line = by_emp.get(item["employee_id"])
        if line is None:
            raise err("unknown_employee", "Сотрудника нет в ведомости")
        amount = _money(item["amount"])
        if amount > line.debt:
            raise DomainError("payout_exceeds_accrued", "Выплата больше начисленного и ещё не выплаченного",
                              status=422, details={"employee_id": str(line.employee_id),
                                                   "available": f"{max(line.debt, ZERO):.2f}"})
        entry = treasury.pay_out_from_account(
            company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount,
            debit_line=Line("2030", "DEBIT", amount, employee_id=line.employee_id), operation_type="PAYROLL_PAY",
            entry_date=paid_on, idempotency_key=f"payroll:{sheet.pk}:pay:{idempotency_key}:{line.pk}",
            description=f"Выплата по ведомости №{sheet.number}", approved_by_id=sheet.approved_by_id,
            source_type="payroll_sheet", source_id=sheet.pk,
            **_confidential(treasury.pay_out_from_account, sheet.is_confidential))
        line.paid += amount
        line.save(update_fields=["paid"])
        payouts.append(PayrollPayout.objects.create(
            company_id=company_id, sheet=sheet, line=line, employee_id=line.employee_id, amount=amount,
            money_account_id=account.pk, paid_by_id=uid, paid_on=paid_on, entry=entry, batch_key=idempotency_key,
            is_confidential=sheet.is_confidential or entry.is_confidential))
    sheet.status = _paid_status(sheet, list(by_emp.values()))
    sheet.save(update_fields=["status"])
    _audit("payroll.paid_out", "payroll_sheet", sheet, total=sum(p.amount for p in payouts), lines=len(payouts))
    return sheet, payouts, True


@transaction.atomic
def give_advance(data: dict, idempotency_key: str):
    """Аванс по зарплате до начисления: Дт 1220 / Кт деньги. Расходом не является; зачитывается при начислении."""
    _require("CEO")  # строгий вариант: до решения директора аванс выдаёт только он
    found = PayrollAdvance.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    emp = Employee.objects.filter(pk=data["employee_id"]).first()
    if emp is None:
        raise err("unknown_employee", "Сотрудник не найден")
    if not emp.is_active:
        raise err("employee_inactive", "Сотрудник неактивен: аванс не выдаётся")
    if _is_director(emp):
        raise err("director_salary_separate", "Расчёты с генеральным директором ведутся отдельно")
    amount = _money(data["amount"])
    company_id, uid = current_company_id(), current_user_id()
    account = treasury_selectors.get_account(company_id, uid, data["money_account_id"])
    if account.currency != "TJS":
        raise err("currency_mismatch", "Аванс по зарплате выдаётся в сомони")
    treasury.lock_accounts(company_id, [account.pk])  # канон §1.5: денежный счёт — до строки сотрудника
    emp = Employee.objects.select_for_update().get(pk=emp.pk)
    adv = PayrollAdvance(company_id=company_id, employee=emp)  # идентификатор нужен проводке как source_id
    paid_on = data.get("paid_on") or business_today()
    if paid_on > business_today():
        raise err("invalid_date", "Дата не может быть в будущем")
    entry = treasury.pay_out_from_account(
        company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount,
        debit_line=Line("1220", "DEBIT", amount, employee_id=emp.pk), operation_type="PAYROLL_ADVANCE",
        entry_date=paid_on, idempotency_key=f"payroll:advance:{idempotency_key}",
        description=f"Аванс по зарплате: {emp.full_name}", approved_by_id=uid, source_type="payroll_advance",
        source_id=adv.pk, **_confidential(treasury.pay_out_from_account, emp.is_confidential))
    adv.amount, adv.money_account_id, adv.paid_by_id, adv.paid_on, adv.entry = amount, account.pk, uid, paid_on, entry
    adv.comment, adv.idempotency_key = data.get("comment", ""), idempotency_key
    adv.is_confidential = emp.is_confidential or entry.is_confidential
    adv.save(force_insert=True)
    _audit("payroll.advance_given", "employee", emp, amount=amount)
    return adv, True


# ---------------------------------------------------------------- №84: удержание долга по подотчёту

WITHHOLDING_SOURCE = "payroll_withholding"


def settings_row():
    return PayrollSettings.objects.filter().first()


@transaction.atomic
def set_withholding_limit(percent, reason: str):
    """Законодательный предел удержания (% от начисленного за месяц). Меняет только CEO; изменение — в аудите.
    Значение не выдумывается системой: CEO вводит его после юридической проверки норм РТ; None — снять."""
    _require("CEO")
    if not (reason or "").strip():
        raise err("reason_required", "Укажите основание (ссылку на норму и результат юридической проверки)")
    if percent is not None:
        percent = Decimal(str(percent))
        if not percent.is_finite() or percent <= 0 or percent > 100 or percent != percent.quantize(CENT):
            raise err("invalid_percent", "Предел — от 0,01 до 100 %, не более двух знаков")
    row = PayrollSettings.objects.select_for_update().first()
    before = row.withholding_limit_percent if row else None
    if row is None:
        row = PayrollSettings(company_id=current_company_id())
    row.withholding_limit_percent, row.updated_by_id = percent, current_user_id()
    row.save()
    audit.record("payroll.withholding_limit_changed", object_type="payroll_settings", object_id=row.pk,
                 data={"before": None if before is None else f"{before:.2f}",
                       "after": None if percent is None else f"{percent:.2f}", "reason": reason.strip()})
    return row


def _accountable_account(emp, request_id):
    """Подотчётный счёт сотрудника по заявке (из выдач под отчёт) — только в сомони, как зарплата."""
    from apps.accountable.models import AccountableIssue

    if emp.user_id is None:
        return None
    issue = (AccountableIssue.unscoped.filter(company_id=emp.company_id, request_id=request_id,
                                             employee_id=emp.user_id, currency="TJS")
             .exclude(status="CANCELLED").first())
    return issue.money_account_id if issue else None


def accountable_debt(employee_id) -> list[dict]:
    """Долг сотрудника по подотчёту по заявкам (деньги на руках, не подтверждённые оплатой и не сданные)."""
    from apps.accountable import selectors as accountable_selectors
    from apps.accountable.models import AccountableIssue

    _require("CEO", "ACCOUNTANT")
    emp = Employee.objects.filter(pk=employee_id).first()
    if emp is None or (emp.is_confidential and current_role() != "CEO") or emp.user_id is None:
        raise not_found()
    out = []
    pairs = (AccountableIssue.unscoped.filter(company_id=emp.company_id, employee_id=emp.user_id, currency="TJS")
             .exclude(status="CANCELLED").values_list("request_id", "money_account_id").distinct())
    for request_id, account_id in pairs:
        left = accountable_selectors.in_hand(request_id, account_id)
        if left > 0:
            out.append({"payment_request_id": str(request_id), "money_account_id": str(account_id),
                        "amount": left, "currency": "TJS"})
    return out


def _withholding_cap(line, limit_percent) -> Decimal:
    cap = ((line.accrued + line.bonus) * limit_percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    taken = sum((w.amount for w in line.withholdings.filter(status="APPROVED")), ZERO)
    return cap - taken


@transaction.atomic
def request_withholding(sheet_id, data: dict, idempotency_key: str):
    """Запрос удержания (бухгалтер или CEO): строка утверждённой ведомости, заявка с долгом по подотчёту,
    сумма, основание и подтверждающий документ. Проводки нет — решает CEO индивидуально."""
    from apps.documents import services as document_services
    from apps.documents.models import StoredFile

    _require("CEO", "ACCOUNTANT")
    found = PayrollWithholding.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    sheet = _sheet(sheet_id)
    if sheet.status not in ("APPROVED", "PARTIALLY_PAID"):
        raise err("invalid_status", "Удержание — только по окончательно утверждённой и не выплаченной ведомости", 409)
    line = PayrollLine.objects.filter(sheet=sheet, employee_id=data.get("employee_id")).select_related(
        "employee").first()
    if line is None:
        raise not_found()
    basis = (data.get("basis") or "").strip()
    if not basis:
        raise err("basis_required", "Укажите законное основание удержания")
    file_ids = [str(f) for f in (data.get("file_ids") or [])]
    if not file_ids:
        raise err("document_required", "Прикрепите подтверждающий документ (заявление сотрудника и т. п.)")
    if len(set(file_ids)) != len(file_ids):
        raise err("validation_error", "Файл указан дважды")
    user = User.objects.get(pk=current_user_id())
    files = [document_services.get_file(user, fid) for fid in file_ids]
    if any(f.document_id is not None or f.owner_type for f in files):
        raise not_found()  # файл уже служит другому объекту
    amount = _money(data.get("amount"))
    account_id = _accountable_account(line.employee, data.get("payment_request_id"))
    if account_id is None:
        raise err("no_accountable_debt", "У сотрудника нет подотчётных средств по этой заявке")
    w = PayrollWithholding.objects.create(
        company_id=sheet.company_id, sheet=sheet, line=line, employee=line.employee,
        payment_request_id=data["payment_request_id"], money_account_id=account_id, amount=amount, basis=basis,
        file_ids=file_ids, file_hashes=[f.sha256 for f in files], requested_by_id=current_user_id(),
        is_confidential=sheet.is_confidential, idempotency_key=idempotency_key)
    StoredFile.objects.filter(pk__in=file_ids, owner_type="").update(owner_type=WITHHOLDING_SOURCE, owner_id=w.pk)
    document_services.lock_files(owner_type=WITHHOLDING_SOURCE, owner_id=w.pk)
    _audit("payroll.withholding_requested", "payroll_sheet", sheet, withholding_id=w.pk, employee=line.employee_id,
           amount=amount)
    return w, True


@transaction.atomic
def approve_withholding(withholding_id, comment=""):
    """Решение CEO по удержанию: Дт 2030 / Кт 1100 одной проводкой. Не больше долга по подотчёту (по книге),
    остатка к выплате по строке и законодательного предела. Без предела в настройках — недоступно."""
    from apps.accountable import selectors as accountable_selectors

    _require("CEO")
    w = PayrollWithholding.objects.filter(pk=withholding_id).first()
    if w is None:
        raise not_found()
    if w.status == "APPROVED":
        return w
    limit = PayrollSettings.objects.values_list("withholding_limit_percent", flat=True).first()
    if limit is None:
        raise err("withholding_limit_not_configured",
                  "Не задан законодательный предел удержания: CEO вводит его после юридической проверки", 409)
    company_id, uid = w.company_id, current_user_id()
    # Канон §1.5: заявка → денежный счёт → прочие (ведомость, строка, удержание).
    from apps.requests import services as request_services

    request_services.lock_request(w.payment_request_id)
    treasury.lock_accounts(company_id, [w.money_account_id])
    sheet = PayrollSheet.objects.select_for_update().get(pk=w.sheet_id)
    line = PayrollLine.objects.select_for_update().get(pk=w.line_id)
    w = PayrollWithholding.objects.select_for_update().get(pk=w.pk)
    if w.status != "REQUESTED":
        if w.status == "APPROVED":
            return w
        raise err("invalid_status", "Удержание уже рассмотрено", 409)
    # Предел перечитывается под блокировкой настроек: параллельное снятие предела CEO не пропускает удержание.
    limit = PayrollSettings.objects.select_for_update().values_list("withholding_limit_percent", flat=True).first()
    if limit is None:
        raise err("withholding_limit_not_configured",
                  "Не задан законодательный предел удержания: CEO вводит его после юридической проверки", 409)
    if sheet.status not in ("APPROVED", "PARTIALLY_PAID"):
        raise err("invalid_status", "Ведомость не в состоянии выплаты", 409)
    in_hand = accountable_selectors.in_hand(w.payment_request_id, w.money_account_id)
    from apps.ledger import selectors as ledger_selectors

    book = ledger_selectors.account_balance(company_id, "1100", money_account_id=w.money_account_id).amount_base
    caps = {"accountable_debt": min(in_hand, book), "salary_due": line.debt,
            "legal_limit": _withholding_cap(line, limit)}
    if w.amount > min(caps.values()):
        raise DomainError("withholding_exceeds_limit", "Удержание больше допустимого",
                          status=422, details={k: f"{max(v, ZERO):.2f}" for k, v in caps.items()})
    entry = treasury.pay_out_from_account(
        company_id=company_id, actor_id=uid, money_account_id=w.money_account_id, amount=w.amount,
        debit_line=Line("2030", "DEBIT", w.amount, employee_id=line.employee_id),
        operation_type="PAYROLL_WITHHOLD_ACCOUNTABLE",
        entry_date=business_today(), idempotency_key=f"payroll:withholding:{w.pk}",
        description=f"Удержание долга по подотчёту из зарплаты, ведомость №{sheet.number}", approved_by_id=uid,
        source_type=WITHHOLDING_SOURCE, source_id=w.pk,
        **_confidential(treasury.pay_out_from_account, sheet.is_confidential))
    line.withheld += w.amount
    line.save(update_fields=["withheld"])
    w.status, w.decided_by_id, w.decided_at, w.decision_comment, w.entry = (
        "APPROVED", uid, timezone.now(), (comment or "").strip(), entry)
    w.save()
    sheet.status = _paid_status(sheet, list(sheet.lines.all()))
    sheet.save(update_fields=["status"])
    _audit("payroll.withholding_approved", "payroll_sheet", sheet, withholding_id=w.pk, amount=w.amount,
           entry_id=entry.pk)
    return w


@transaction.atomic
def reject_withholding(withholding_id, reason: str):
    _require("CEO")
    w = PayrollWithholding.objects.select_for_update().filter(pk=withholding_id).first()
    if w is None:
        raise not_found()
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину отказа")
    if w.status != "REQUESTED":
        raise err("invalid_status", "Удержание уже рассмотрено", 409)
    w.status, w.decided_by_id, w.decided_at, w.decision_comment = "REJECTED", current_user_id(), timezone.now(), \
        reason.strip()
    w.save()
    _audit("payroll.withholding_rejected", "payroll_sheet", w.sheet, withholding_id=w.pk, reason=reason.strip())
    return w


def withheld_on(request_id, account_id) -> Decimal:
    """Для подотчёта: сколько долга по заявке погашено утверждёнными удержаниями из зарплаты."""
    from django.db.models import Sum

    return PayrollWithholding.unscoped.filter(payment_request_id=request_id, money_account_id=account_id,
                                              status="APPROVED").aggregate(s=Sum("amount"))["s"] or ZERO


# ---------------------------------------------------------------- исправление через корректировку

def _entry_kind(entry):
    """('ACCRUAL', sheet) | ('PAYOUT', payout) | ('PART', sheet) | ('WITHHOLDING', w) | None."""
    if (entry.source_type or "") == WITHHOLDING_SOURCE:
        w = PayrollWithholding.unscoped.filter(company_id=entry.company_id, pk=entry.source_id).first()
        return ("WITHHOLDING", w) if w is not None and w.entry_id == entry.pk else None
    if (entry.source_type or "") != "payroll_sheet":
        return None
    payout = PayrollPayout.unscoped.filter(company_id=entry.company_id, entry_id=entry.pk).first()
    if payout is not None:
        return "PAYOUT", payout
    sheet = PayrollSheet.unscoped.filter(company_id=entry.company_id, pk=entry.source_id).first()
    if sheet is None:
        return None
    if sheet.accrual_entry_id == entry.pk:
        return "ACCRUAL", sheet
    return "PART", sheet


def reversal_block_reason(entry):
    """Запрет общего сторно (ledger.hooks.register_reversal_guard). Сторнируются только выплата и начисление
    ведомости целиком — вместе с пересчётом ведомости обработчиком владельца."""
    if (entry.source_type or "") == "payroll_advance":
        return "Аванс по зарплате общим сторно не исправляется"
    found = _entry_kind(entry)
    if found is None:
        return None
    kind, obj = found
    if kind == "PART":
        return "Премии, удержания и зачёт аванса отменяются только вместе с начислением ведомости"
    if kind == "PAYOUT" and PayrollPayoutReversal.unscoped.filter(payout_id=obj.pk).exists():
        return "Выплата уже сторнирована"
    if kind == "WITHHOLDING" and obj.status != "APPROVED":
        return "Удержание уже сторнировано"
    if kind == "ACCRUAL":
        paid = PayrollLine.unscoped.filter(sheet_id=obj.pk, paid__gt=0).exists()
        if paid:
            return "По ведомости есть выплаты: сначала сторнируйте выплаты"
        if PayrollLine.unscoped.filter(sheet_id=obj.pk, withheld__gt=0).exists():
            return "По ведомости есть удержания долга по подотчёту: сначала сторнируйте их"
    return None


def before_entry_reversal(entry, adjustment=None) -> None:
    """Обработчик «перед сторно»: блокировка ведомости (корневой документ) до денежных счетов и проверка."""
    found = _entry_kind(entry)
    if found is None:
        return
    if adjustment is not None and getattr(adjustment, "kind", "REVERSAL") != "REVERSAL":
        raise err("not_reversible", "Операция зарплаты исправляется сторно и повторным вводом", status=409)
    sheet_id = found[1].sheet_id if found[0] in ("PAYOUT", "WITHHOLDING") else found[1].pk
    PayrollSheet.unscoped.select_for_update().filter(company_id=entry.company_id, pk=sheet_id).first()
    reason = reversal_block_reason(entry)
    if reason:
        raise err("not_reversible", reason, status=409)


def after_entry_reversal(entry, reversal, adjustment) -> None:
    """Обработчик «после сторно», в той же транзакции: ведомость приводится в соответствие с книгой.

    Выплата: уменьшается «выплачено» по строке, пересчитывается статус ведомости.
    Начисление: сторнируются также премии, удержания и зачёт авансов; авансы снова открыты; ведомость
    возвращается в черновик и перестаёт занимать бюджет статьи «Оплата труда». Исключение откатывает всё.
    """
    found = _entry_kind(entry)
    if found is None:
        return
    kind, obj = found
    uid = current_user_id() or adjustment.decided_by_id
    reason = getattr(adjustment, "reason", "") or ""
    if kind == "PAYOUT":
        payout = obj
        if PayrollPayoutReversal.unscoped.filter(payout_id=payout.pk).exists():
            return
        sheet = PayrollSheet.unscoped.select_for_update().get(pk=payout.sheet_id)
        line = PayrollLine.unscoped.select_for_update().get(pk=payout.line_id)
        if line.paid < payout.amount:
            raise err("payroll_inconsistent", "Выплачено по строке меньше сторнируемой выплаты", status=409)
        line.paid -= payout.amount
        line.save(update_fields=["paid"])
        PayrollPayoutReversal.unscoped.create(
            company_id=sheet.company_id, payout=payout, reversal_entry=reversal, adjustment_id=adjustment.pk,
            reason=reason, reversed_by_id=uid, is_confidential=payout.is_confidential)
        sheet.status = _paid_status(sheet, list(PayrollLine.unscoped.filter(sheet_id=sheet.pk)))
        sheet.save(update_fields=["status"])
        _audit_as(sheet.company_id, uid, "payroll.payout_reversed", sheet, payout_id=str(payout.pk),
                  amount=payout.amount, adjustment_id=str(adjustment.pk))
        return
    if kind == "WITHHOLDING":
        # Сторно удержания восстанавливает и долг по подотчёту (Кт 1100 сторнирован), и «к выплате» по строке.
        w = PayrollWithholding.unscoped.select_for_update().get(pk=obj.pk)
        if w.status != "APPROVED":
            return
        sheet = PayrollSheet.unscoped.select_for_update().get(pk=w.sheet_id)
        line = PayrollLine.unscoped.select_for_update().get(pk=w.line_id)
        if line.withheld < w.amount:
            raise err("payroll_inconsistent", "Удержано по строке меньше сторнируемого удержания", status=409)
        line.withheld -= w.amount
        line.save(update_fields=["withheld"])
        w.status, w.reversal_entry = "REVERSED", reversal
        w.save(update_fields=["status", "reversal_entry"])
        sheet.status = _paid_status(sheet, list(PayrollLine.unscoped.filter(sheet_id=sheet.pk)))
        sheet.save(update_fields=["status"])
        _audit_as(sheet.company_id, uid, "payroll.withholding_reversed", sheet, withholding_id=str(w.pk),
                  amount=w.amount, adjustment_id=str(adjustment.pk), reason=reason)
        return
    if kind != "ACCRUAL":
        raise err("not_reversible", "Эта проводка зарплаты отдельно не сторнируется", status=409)
    sheet = PayrollSheet.unscoped.select_for_update().get(pk=obj.pk)
    lines = list(PayrollLine.unscoped.select_for_update().filter(sheet_id=sheet.pk))
    if any(ln.paid > 0 for ln in lines):
        raise err("not_reversible", "По ведомости есть выплаты: сначала сторнируйте выплаты", status=409)
    date = reversal.entry_date
    for name in ("bonus_entry_id", "deduction_entry_id", "offset_entry_id"):
        entry_id = getattr(sheet, name)
        if entry_id:
            ledger.reverse_entry(company_id=sheet.company_id, actor_id=uid, entry_id=entry_id,
                                 adjustment_id=adjustment.pk, entry_date=date, reason=reason,
                                 idempotency_key=f"adj:{adjustment.pk}:payroll:{entry_id}")
    # зачтённые авансы снова открыты (в обратном порядке зачёта)
    for ln in lines:
        left = ln.advance_offset
        if left <= 0:
            continue
        for adv in PayrollAdvance.unscoped.select_for_update().filter(
                company_id=sheet.company_id, employee_id=ln.employee_id, offset_total__gt=0).order_by(
                "-paid_on", "-created_at"):
            part = min(adv.offset_total, left)
            adv.offset_total -= part
            adv.save(update_fields=["offset_total"])
            left -= part
            if left <= 0:
                break
        if left > 0:
            raise err("payroll_inconsistent", "Зачтённый аванс не найден среди авансов сотрудника", status=409)
        ln.advance_offset = ZERO
        ln.save(update_fields=["advance_offset"])
    PayrollAccrualReversal.unscoped.create(
        company_id=sheet.company_id, sheet=sheet, accrual_round=sheet.accrual_round, adjustment_id=adjustment.pk,
        reason=reason, reversed_by_id=uid, is_confidential=sheet.is_confidential)
    sheet.accrual_entry = sheet.bonus_entry = sheet.deduction_entry = sheet.offset_entry = None
    sheet.accrual_round += 1
    sheet.status, sheet.approved_by_id, sheet.approved_at = "DRAFT", None, None
    sheet.budget_overrun = False
    sheet.return_comment = f"Начисление отменено корректировкой: {reason}"[:2000]
    sheet.save()
    _audit_as(sheet.company_id, uid, "payroll.accrual_reversed", sheet, adjustment_id=str(adjustment.pk),
              reason=reason)


def _audit_as(company_id, actor_id, action, sheet, **data):
    payload = {k: (f"{v:.2f}" if isinstance(v, Decimal) else v) for k, v in data.items()}
    audit.record(action, company_id=company_id, actor_id=actor_id, object_type="payroll_sheet",
                 object_id=str(sheet.pk), data=payload)
    if actor_id:
        _event(sheet, action, actor_id, payload)


@transaction.atomic
def request_correction(sheet_id, *, kind, payout_id=None, withholding_id=None, reason, idempotency_key):
    """Запрос корректировки (сторно) выплаты или начисления ведомости. Проводит её утверждение директора —
    одной транзакцией с пересчётом ведомости. Отмену начисления запрашивает только директор; сторно выплаты —
    директор или тот, кто её провёл."""
    from apps.adjustments import services as adjustments

    _require("CEO", "ACCOUNTANT", "CASHIER")
    role, uid = current_role(), current_user_id()
    sheet = PayrollSheet.objects.filter(pk=sheet_id).first()
    if sheet is None or (sheet.is_confidential and role != "CEO"):
        raise not_found()
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину")
    if kind == "PAYOUT":
        payout = PayrollPayout.objects.filter(pk=payout_id, sheet=sheet).first()
        if payout is None or (role != "CEO" and payout.paid_by_id != uid):
            raise not_found()
        entry_id = payout.entry_id
    elif kind == "ACCRUAL":
        if role != "CEO" or not sheet.accrual_entry_id:
            raise not_found()
        entry_id = sheet.accrual_entry_id
    elif kind == "WITHHOLDING":
        w = PayrollWithholding.objects.filter(pk=withholding_id, sheet=sheet, status="APPROVED").first()
        if w is None or role != "CEO":  # проводку удержания провёл CEO — он же запрашивает её сторно
            raise not_found()
        entry_id = w.entry_id
    else:
        raise err("invalid_kind", "Вид исправления: PAYOUT, ACCRUAL или WITHHOLDING")
    adj = adjustments.request_adjustment(
        company_id=sheet.company_id, actor_id=uid, target_type="journal_entry", target_id=entry_id,
        reason=reason, idempotency_key=f"payroll:{sheet.pk}:correction:{idempotency_key}")
    _audit("payroll.correction_requested", "payroll_sheet", sheet, kind=kind, adjustment_id=str(adj.pk))
    return adj


# ---------------------------------------------------------------- импорт табеля из Excel

IMPORT_HEADER = ("Сотрудник", "Дата", "Объект (код)", "Дни")
IMPORT_MAX_ROWS = 5000


def timesheet_template() -> bytes:
    """Шаблон Excel для табеля: одна строка — сотрудник, дата, код объекта, доля дня (0 < дни ≤ 1)."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Табель"
    ws.append(list(IMPORT_HEADER))
    for col, width in zip("ABCD", (36, 14, 18, 8), strict=True):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_timesheet_xlsx(content: bytes, period: dt.date):
    """Разбор файла. Возвращает (строки, ошибки); ошибки — список {row, column, message}."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # повреждённый файл или не xlsx
        raise err("invalid_file", "Файл не читается как Excel (.xlsx)") from exc
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True, max_row=IMPORT_MAX_ROWS + 2))
    if not rows or [str(c or "").strip() for c in rows[0][:4]] != list(IMPORT_HEADER):
        raise err("invalid_template", "Первая строка должна совпадать с шаблоном: " + ", ".join(IMPORT_HEADER))
    if len(rows) > IMPORT_MAX_ROWS + 1:
        raise err("too_many_rows", f"В файле больше {IMPORT_MAX_ROWS} строк")
    employees = defaultdict(list)
    for emp in selectors.visible_employees().filter(department="PRODUCTION", is_active=True):
        employees[" ".join(emp.full_name.lower().split())].append(emp)
    projects = {p["code"].strip().lower(): p["id"] for p in project_selectors.project_codes()}
    end = _period_end(period)
    lines, errors = [], []

    def bad(row_no, column, message):
        errors.append({"row": row_no, "column": column, "message": message})

    for row_no, row in enumerate(rows[1:], start=2):
        cells = list(row[:4]) + [None] * (4 - len(row[:4]))
        if all(c is None or str(c).strip() == "" for c in cells):
            continue
        name, date, code, days = cells
        found = employees.get(" ".join(str(name or "").lower().split()), [])
        if len(found) != 1:
            bad(row_no, IMPORT_HEADER[0], "Сотрудник не найден среди производственных" if not found
                else "Несколько сотрудников с таким именем")
        if isinstance(date, dt.datetime):
            date = date.date()
        elif isinstance(date, str):
            try:
                date = dt.datetime.strptime(date.strip(), "%d.%m.%Y").date()
            except ValueError:
                date = None
        if not isinstance(date, dt.date):
            bad(row_no, IMPORT_HEADER[1], "Дата не распознана (формат ДД.ММ.ГГГГ)")
        elif not (period <= date <= end):
            bad(row_no, IMPORT_HEADER[1], "Дата вне периода табеля")
        project_id = projects.get(str(code or "").strip().lower())
        if project_id is None:
            bad(row_no, IMPORT_HEADER[2], "Объект с таким кодом не найден")
        try:
            # число из Excel приходит как float: переводим через строку и округляем до сотых (доля дня, не деньги)
            d = Decimal(str(days).replace(",", ".")).quantize(CENT, rounding=ROUND_HALF_UP)
            if d <= 0 or d > 1:
                raise ValueError
        except (ArithmeticError, ValueError, TypeError):
            d = None
            bad(row_no, IMPORT_HEADER[3], "Дни: число больше 0 и не больше 1")
        if len(found) == 1 and isinstance(date, dt.date) and project_id and d is not None:
            lines.append({"employee_id": found[0].pk, "date": date, "project_id": project_id, "days": d,
                          "_row": row_no})
    return lines, errors


@transaction.atomic
def import_timesheet(period: dt.date, content: bytes, file_name: str, idempotency_key: str):
    """Импорт табеля из Excel. Файл с ошибками не импортируется вовсе: возвращается полный перечень строк с
    ошибками. Повторная загрузка того же файла (по содержимому) возвращает уже созданный табель."""
    _require("CHIEF_ENGINEER")
    sha = hashlib.sha256(content).hexdigest()
    done = TimesheetImport.objects.filter(file_sha256=sha).select_related("timesheet").first()
    if done:
        return done.timesheet, False
    found = Timesheet.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    period = _period(period)
    lines, errors = _parse_timesheet_xlsx(content, period)
    if not errors and not lines:
        raise err("empty_timesheet", "В файле нет строк табеля")
    seen, per_day = {}, defaultdict(lambda: ZERO)
    for ln in lines:
        k = (ln["employee_id"], ln["date"], ln["project_id"])
        if k in seen:
            errors.append({"row": ln["_row"], "column": "", "message": f"Повтор строки {seen[k]}"})
        seen.setdefault(k, ln["_row"])
        per_day[k[:2]] += ln["days"]
        if per_day[k[:2]] > 1:
            errors.append({"row": ln["_row"], "column": IMPORT_HEADER[3],
                           "message": "За один день сотруднику поставлено больше одного дня"})
    if errors:
        raise DomainError("import_errors", "В файле есть ошибки, табель не импортирован", status=422,
                          details={"errors": sorted(errors, key=lambda e: e["row"])[:500], "total": len(errors)})
    clean = [{k: v for k, v in ln.items() if k != "_row"} for ln in lines]
    _check_timesheet_lines(period, clean)
    ts = Timesheet.objects.create(company_id=current_company_id(), period=period, created_by_id=current_user_id(),
                                  idempotency_key=idempotency_key)
    _write_lines(ts, clean)
    TimesheetImport.objects.create(company_id=ts.company_id, timesheet=ts, file_sha256=sha,
                                   file_name=(file_name or "")[:255], rows=len(clean),
                                   imported_by_id=current_user_id())
    _audit("payroll.timesheet_imported", "timesheet", ts, period=period, rows=len(clean), file_sha256=sha)
    return ts, True

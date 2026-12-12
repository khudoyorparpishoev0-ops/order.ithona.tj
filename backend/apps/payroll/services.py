"""Команды зарплаты. Начисление и выплата — разные проводки; обе идут через ledger/treasury.

Порядок блокировок: ведомость (корневой документ, как заявка) → бюджет (LABOR) → денежный счёт → авансы.
Расчёт ведётся в TJS. Зарплата генерального директора здесь не начисляется (модуль `director`).
"""
import calendar
import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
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
    PayrollAdvance,
    PayrollLine,
    PayrollLineProject,
    PayrollPayout,
    PayrollSheet,
    Timesheet,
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


def _period(value: dt.date) -> dt.date:
    if value.day != 1:
        raise err("invalid_period", "Период — первый день месяца")
    return value


def _period_end(period: dt.date) -> dt.date:
    return period.replace(day=calendar.monthrange(period.year, period.month)[1])


def _audit(action, obj_type, obj, **data):
    audit.record(action, object_type=obj_type, object_id=obj.pk, data={k: str(v) for k, v in data.items()})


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
    skipped, rows = [], []  # rows: (employee, days, accrued, {project_id: (days, amount)})
    taken = set(PayrollLine.objects.filter(period=period).values_list("employee_id", flat=True))
    employees = Employee.objects.filter(department=scope, is_active=True, is_confidential=confidential)
    timesheets = []
    if scope == "OFFICE":
        for emp in employees:
            if emp.pk in taken:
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
        timesheets = list(Timesheet.objects.select_for_update().filter(period=period, status="ACCEPTED",
                                                                       sheet__isnull=True))
        by_emp = defaultdict(lambda: defaultdict(lambda: [ZERO, ZERO]))
        emp_map = {e.pk: e for e in employees}
        bad = {}
        for ln in TimesheetLine.objects.filter(timesheet__in=timesheets).order_by("work_date"):
            emp = emp_map.get(ln.employee_id)
            if emp is None or ln.employee_id in taken:
                bad.setdefault(ln.employee_id, "already_in_sheet" if ln.employee_id in taken else "not_active")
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
    if not rows:
        raise err("nothing_to_accrue", "Нет начислений за период: нет принятых табелей или ставок")
    sheet = PayrollSheet.objects.create(
        company_id=company_id, number=next_number("payroll_sheet"), period=period, scope=scope,
        is_confidential=confidential, created_by_id=current_user_id(), idempotency_key=idempotency_key)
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
    _audit("payroll.sheet_created", "payroll_sheet", sheet, period=period, scope=scope, lines=len(rows))
    return sheet, True, skipped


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
            for pid, part in _split(ln.accrued + ln.bonus, weights):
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
            lines=entry_lines, idempotency_key=f"payroll:{sheet.pk}:{suffix}", approved_by_id=uid,
            source_type="payroll_sheet", source_id=sheet.pk,
            description=f"Ведомость №{sheet.number} за {sheet.period:%m.%Y}")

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
            deduct.append(Line("2070" if ln.deduction_kind == "THIRD_PARTY" else "4020", "CREDIT", ln.deduction))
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
            source_type="payroll_sheet", source_id=sheet.pk)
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
    emp = Employee.objects.select_for_update().filter(pk=data["employee_id"]).first()
    if emp is None:
        raise err("unknown_employee", "Сотрудник не найден")
    amount = _money(data["amount"])
    company_id, uid = current_company_id(), current_user_id()
    account = treasury_selectors.get_account(company_id, uid, data["money_account_id"])
    if account.currency != "TJS":
        raise err("currency_mismatch", "Аванс по зарплате выдаётся в сомони")
    paid_on = data.get("paid_on") or business_today()
    if paid_on > business_today():
        raise err("invalid_date", "Дата не может быть в будущем")
    entry = treasury.pay_out_from_account(
        company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount,
        debit_line=Line("1220", "DEBIT", amount, employee_id=emp.pk), operation_type="PAYROLL_ADVANCE",
        entry_date=paid_on, idempotency_key=f"payroll:advance:{idempotency_key}",
        description=f"Аванс по зарплате: {emp.full_name}", approved_by_id=uid, source_type="payroll_advance")
    adv = PayrollAdvance.objects.create(
        company_id=company_id, employee=emp, amount=amount, money_account_id=account.pk, paid_by_id=uid,
        paid_on=paid_on, entry=entry, comment=data.get("comment", ""), idempotency_key=idempotency_key,
        is_confidential=emp.is_confidential or entry.is_confidential)
    _audit("payroll.advance_given", "employee", emp, amount=amount)
    return adv, True

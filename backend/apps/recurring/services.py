"""Команды графиков регулярных платежей.

График утверждает CEO один раз. По утверждённому графику заявка на период создаётся идемпотентно и приходит
утверждённой с резервом — на основании решения CEO по графику. Если автоутверждение невозможно (превышение
бюджета, нехватка свободных средств), заявка остаётся на утверждении у CEO: строгий вариант, ничего не
утверждается «по умолчанию». Денег система не переводит: оплату выполняет ответственный вручную.
"""
import calendar
import datetime as dt
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.numbering import next_number
from apps.core.rls import rls_context
from apps.core.timeutils import business_date, business_today
from apps.counterparties import selectors as counterparty_selectors
from apps.expenses import selectors as expense_selectors
from apps.projects import selectors as project_selectors
from apps.requests import services as request_services

from . import selectors
from .models import Periodicity, RecurringOccurrence, RecurringSchedule, ScheduleStatus
from .schedule import HORIZON_DAYS

CENT = Decimal("0.01")
# Существенные условия: их изменение в утверждённом графике требует нового утверждения CEO.
MATERIAL = ("supplier_id", "payee", "expense_category_id", "project_id", "budget_item", "amount", "approved_limit",
            "currency", "periodicity", "pay_day", "valid_from", "valid_to", "responsible_id")
EDITABLE = MATERIAL + ("title", "required_doc_types")


def err(code, message, status=422):
    return DomainError(code, message, status=status)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _require_ceo():
    if current_role() != "CEO":
        raise not_found()


def _money(value, name) -> Decimal:
    amount = Decimal(str(value))
    if amount <= 0 or amount != amount.quantize(CENT):
        raise err("invalid_amount", f"Некорректная сумма: {name}")
    return amount


def _audit(action, schedule, **data):
    audit.record(action, object_type="recurring_schedule", object_id=schedule.pk,
                 data={"number": schedule.number, **{k: str(v) for k, v in data.items()}})


def _validate(s: RecurringSchedule):
    category = expense_selectors.get_category(s.expense_category_id)
    if category is None or not category.is_active:
        raise err("unknown_category", "Категория расхода не найдена")
    if s.supplier_id and counterparty_selectors.get_supplier(s.supplier_id) is None:
        raise err("unknown_supplier", "Поставщик не найден")
    if not s.supplier_id and not (s.payee or "").strip():
        raise err("payee_required", "Укажите получателя платежа")
    if s.project_id:
        if not project_selectors.is_open_for_requests(s.project_id):
            raise err("project_not_open", "Проект недоступен для заявок")
        s.budget_item = s.budget_item or category.budget_item
        if not s.budget_item:
            raise err("budget_item_required", "Укажите статью бюджета")
    else:
        if category.kind == "PROJECT":
            raise err("project_required", "Для расхода проекта укажите проект")
        s.budget_item = ""
    s.amount, s.approved_limit = _money(s.amount, "amount"), _money(s.approved_limit, "approved_limit")
    if s.approved_limit < s.amount:
        raise err("limit_below_amount", "Утверждённый лимит не может быть меньше суммы платежа")
    s.currency = (s.currency or "TJS").upper()
    if s.periodicity not in Periodicity.values:
        raise err("invalid_periodicity", "Периодичность: WEEKLY, MONTHLY, QUARTERLY, YEARLY")
    top = 7 if s.periodicity == Periodicity.WEEKLY else 31
    if not 1 <= int(s.pay_day) <= top:
        raise err("invalid_pay_day", f"День оплаты: от 1 до {top}")
    if s.valid_to and s.valid_to < s.valid_from:
        raise err("invalid_period", "Срок действия графика заканчивается раньше, чем начинается")
    from apps.identity.models import User

    if not User.objects.filter(pk=s.responsible_id, is_active=True).exists():
        raise err("unknown_responsible", "Ответственный не найден")


def _apply(s, data):
    for field in EDITABLE:
        if field in data:
            setattr(s, field, data[field])


@transaction.atomic
def create_schedule(data: dict, idempotency_key: str):
    _require_ceo()
    found = RecurringSchedule.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    s = RecurringSchedule(company_id=current_company_id(), created_by_id=current_user_id(),
                          idempotency_key=idempotency_key)
    _apply(s, data)
    if "approved_limit" not in data:
        s.approved_limit = data.get("amount")
    _validate(s)
    s.number = next_number("recurring_schedule")
    s.save()
    _audit("recurring.schedule_created", s, amount=s.amount, limit=s.approved_limit)
    return s, True


def _locked(schedule_id) -> RecurringSchedule:
    s = RecurringSchedule.objects.select_for_update().filter(pk=schedule_id).first()
    if s is None:
        raise not_found()
    return s


@transaction.atomic
def update_schedule(schedule_id, data: dict):
    """Правка графика. Изменение существенных условий утверждённого графика возвращает его в черновик:
    новые заявки не формируются, пока CEO не утвердит график заново."""
    _require_ceo()
    s = _locked(schedule_id)
    if s.status == ScheduleStatus.EXPIRED:
        raise err("invalid_status", "График прекращён", 409)
    before = {f: getattr(s, f) for f in MATERIAL}
    _apply(s, data)
    _validate(s)
    changed = sorted(f for f in MATERIAL if getattr(s, f) != before[f])
    if changed and s.status != ScheduleStatus.DRAFT:
        s.status, s.approved_by_id, s.approved_at = ScheduleStatus.DRAFT, None, None
        s.status_comment = "Изменены существенные условия: требуется новое утверждение"
    s.save()
    _audit("recurring.schedule_updated", s, changed=",".join(changed), status=s.status)
    return s


@transaction.atomic
def approve_schedule(schedule_id):
    _require_ceo()
    s = _locked(schedule_id)
    if s.status == ScheduleStatus.APPROVED:
        return s
    if s.status != ScheduleStatus.DRAFT:
        raise err("invalid_status", "Утвердить можно только черновик графика", 409)
    _validate(s)
    s.status, s.approved_by_id, s.approved_at = ScheduleStatus.APPROVED, current_user_id(), timezone.now()
    s.status_comment = ""
    s.save()
    _audit("recurring.schedule_approved", s, amount=s.amount, limit=s.approved_limit)
    return s


@transaction.atomic
def set_status(schedule_id, action: str, comment: str = ""):
    _require_ceo()
    s = _locked(schedule_id)
    target = {"suspend": (ScheduleStatus.APPROVED, ScheduleStatus.SUSPENDED),
              "resume": (ScheduleStatus.SUSPENDED, ScheduleStatus.APPROVED)}.get(action)
    if action == "terminate":
        if s.status == ScheduleStatus.EXPIRED:
            return s
        s.status = ScheduleStatus.EXPIRED  # досрочное прекращение (канон §9.7); созданные заявки остаются
    else:
        if s.status == target[1]:
            return s
        if s.status != target[0]:
            raise err("invalid_status", "Действие недоступно в текущем статусе графика", 409)
        s.status = target[1]
    s.status_comment = comment or ""
    s.save()
    _audit(f"recurring.schedule_{action}", s, comment=comment)
    return s


# ---------------------------------------------------------------- сроки платежей

def _clamp(year, month, day) -> dt.date:
    return dt.date(year, month, min(day, calendar.monthrange(year, month)[1]))


def due_dates(s: RecurringSchedule, start: dt.date, end: dt.date) -> list[tuple[dt.date, dt.date]]:
    """Сроки оплаты графика в [start, end] и внутри срока действия: список (начало периода, срок).
    Если дня нет в месяце (31-е), берётся последний день месяца."""
    start = max(start, s.valid_from)
    end = min(end, s.valid_to) if s.valid_to else end
    out = []
    if start > end:
        return out
    if s.periodicity == Periodicity.WEEKLY:
        day = start + dt.timedelta(days=(s.pay_day - start.isoweekday()) % 7)
        while day <= end:
            out.append((day - dt.timedelta(days=day.isoweekday() - 1), day))
            day += dt.timedelta(days=7)
        return out
    step = {Periodicity.MONTHLY: 1, Periodicity.QUARTERLY: 3, Periodicity.YEARLY: 12}[s.periodicity]
    year, month = s.valid_from.year, s.valid_from.month
    if _clamp(year, month, s.pay_day) < s.valid_from:  # первый срок — не раньше начала действия
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    while True:
        due = _clamp(year, month, s.pay_day)
        if due > end:
            return out
        if due >= start:
            out.append((dt.date(year, month, 1), due))
        month += step
        year, month = year + (month - 1) // 12, (month - 1) % 12 + 1


# ---------------------------------------------------------------- формирование заявок

def _create_occurrence(s: RecurringSchedule, period_start: dt.date, due: dt.date) -> RecurringOccurrence:
    payee = s.supplier.name if s.supplier_id else s.payee
    basis = (f"Утверждено по графику регулярных платежей №{s.number}, решение генерального директора "
             f"от {business_date(s.approved_at):%d.%m.%Y}")
    req, auto, note = request_services.create_scheduled(
        idempotency_key=f"recurring:{s.pk}:{period_start.isoformat()}",
        data={"expense_category_id": s.expense_category_id, "project_id": s.project_id,
              "budget_item": s.budget_item, "supplier_id": s.supplier_id,
              "purpose": f"{s.title}: {payee}, срок {due:%d.%m.%Y}"[:500], "currency": s.currency,
              "requested_amount": s.amount, "due_date": due, "responsible_id": s.responsible_id},
        basis=basis)
    occ = RecurringOccurrence.objects.create(company_id=s.company_id, schedule=s, period_start=period_start,
                                             due_date=due, payment_request=req, auto_approved=auto, note=note[:255])
    audit.record("recurring.request_generated", object_type="recurring_schedule", object_id=s.pk,
                 data={"number": s.number, "period": period_start.isoformat(), "request_id": str(req.pk),
                       "auto_approved": auto, "note": note})
    return occ


def generate_for_schedule(schedule_id, today: dt.date | None = None, horizon_days: int = HORIZON_DAYS) -> list:
    """Формирует недостающие заявки графика со сроком до today + horizon_days. Вызывается в контексте CEO,
    утвердившего график. Каждая заявка — отдельная транзакция; (график, период) уникальны."""
    today = today or business_today()
    created = []
    with transaction.atomic():
        s = _locked(schedule_id)
        if s.status == ScheduleStatus.APPROVED and s.valid_to and s.valid_to < today:
            s.status, s.status_comment = ScheduleStatus.EXPIRED, "Срок действия графика истёк"
            s.save()
            _audit("recurring.schedule_expired", s)
    if s.status not in (ScheduleStatus.APPROVED, ScheduleStatus.EXPIRED) or s.approved_at is None:
        return created
    if s.status == ScheduleStatus.EXPIRED and s.status_comment != "Срок действия графика истёк":
        return created  # прекращён досрочно — новые заявки не формируются
    # Пропущенные сроки (задача не запускалась) не теряются: формируются начиная с даты утверждения графика.
    first = max(s.valid_from, business_date(s.approved_at))
    done = set(RecurringOccurrence.objects.filter(schedule=s).values_list("period_start", flat=True))
    for period_start, due in due_dates(s, first, today + dt.timedelta(days=horizon_days)):
        if period_start in done:
            continue
        try:
            with transaction.atomic():
                _locked(schedule_id)
                if RecurringOccurrence.objects.filter(schedule=s, period_start=period_start).exists():
                    continue
                created.append(_create_occurrence(s, period_start, due))
        except IntegrityError:
            continue  # параллельный запуск уже создал заявку этого периода
    return created


def generate_for_company(company_id, today: dt.date | None = None, horizon_days: int = HORIZON_DAYS) -> dict:
    """Точка входа фоновой задачи для одной компании. Повторный запуск дублей не создаёт."""
    with rls_context(company_id, role="CEO"):
        rows = list(RecurringSchedule.objects.filter(status=ScheduleStatus.APPROVED)
                    .values_list("pk", "approved_by_id").order_by("number"))
    result = {"schedules": len(rows), "created": 0, "auto_approved": 0, "errors": 0}
    for schedule_id, approver_id in rows:
        try:
            with rls_context(company_id, approver_id, "CEO"):
                made = generate_for_schedule(schedule_id, today, horizon_days)
        except DomainError as exc:  # ошибка одного графика не останавливает остальные и не скрывается
            result["errors"] += 1
            with rls_context(company_id, approver_id, "CEO"):
                audit.record("recurring.generation_failed", object_type="recurring_schedule", object_id=schedule_id,
                             data={"code": exc.code, "message": str(exc.detail)})
            continue
        result["created"] += len(made)
        result["auto_approved"] += sum(1 for o in made if o.auto_approved)
    return result


@transaction.atomic
def change_occurrence_amount(occurrence_id, *, amount, reason):
    """Фактическая сумма периода отличается от графика (например, счёт за коммунальные услуги).
    В пределах утверждённого лимита заявка остаётся утверждённой; выше лимита — решение CEO."""
    occ = RecurringOccurrence.objects.select_related("schedule").filter(pk=occurrence_id).first()
    if occ is None or selectors.visible_schedules().filter(pk=occ.schedule_id).first() is None:
        raise not_found()
    req, outcome = request_services.change_scheduled_amount(
        occ.payment_request_id, new_amount=amount, limit=occ.schedule.approved_limit, reason=reason)
    audit.record("recurring.amount_changed", object_type="recurring_schedule", object_id=occ.schedule_id,
                 data={"request_id": str(req.pk), "amount": str(amount), "outcome": outcome})
    return occ, req, outcome

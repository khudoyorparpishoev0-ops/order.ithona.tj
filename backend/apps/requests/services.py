"""Команды заявок. Каждая — одна транзакция; первой блокируется строка заявки (канон §1.5:
payment_request → budget → money_account → reservation). Запись в книгу — только ledger.post_entry / treasury."""
import datetime as dt
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.numbering import next_number
from apps.core.rls import rls_context
from apps.core.timeutils import business_today
from apps.counterparties import selectors as counterparty_selectors
from apps.documents import access as document_access
from apps.documents import selectors as document_selectors
from apps.documents import services as document_services
from apps.documents.models import Document as StoredDocument
from apps.expenses import selectors as expense_selectors
from apps.ledger import selectors as ledger_selectors
from apps.ledger import services as ledger
from apps.ledger.services import Line
from apps.projects import selectors as project_selectors
from apps.projects import services as project_services
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

from . import selectors
from .models import (
    RECEIPT_DOC_TYPES,
    ApprovalEvent,
    ApprovalStatus,
    CloseMode,
    DocumentAllocation,
    DocumentStatus,
    ExpenseRecognition,
    OperationReversal,
    Payment,
    PaymentRequest,
    PaymentRequestItem,
    PaymentStatus,
    RequestDocument,
    SupplierOffset,
    SupplierRefund,
    VerificationStatus,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
BASE = "TJS"
V = VerificationStatus
EDITABLE = (ApprovalStatus.DRAFT, ApprovalStatus.RETURNED)
PAY_OP = {"OFFICE_CASH": "PAY_CASHIER", "ACCOUNTABLE": "PAY_ACCOUNTABLE", "BANK": "PAY_BANK",
          "HOME_CASH": "PAY_HOME", "CEO_ON_HAND": "PAY_CEO"}
FUND_KINDS = {"OFFICE_CASH", "BANK", "HOME_CASH", "CEO_ON_HAND"}
DUPLICATE_WINDOW = dt.timedelta(hours=24)


def err(code, message, status=422, details=None):
    return DomainError(code, message, status=status, details=details)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _is_ceo():
    return current_role() == "CEO"


def _require_ceo():
    """Закрытое для роли действие неотличимо от несуществующего ресурса."""
    if not _is_ceo():
        raise not_found()


def _amount(value, name="amount") -> Decimal:
    if isinstance(value, float):
        raise err("invalid_amount", "float запрещён для денежных сумм")
    try:
        value = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001
        raise err("invalid_amount", f"Недопустимая сумма: {name}") from exc
    if not value.is_finite() or value != value.quantize(CENT) or value <= 0:
        raise err("invalid_amount", f"Сумма должна быть положительной, не более двух знаков: {name}")
    return value.quantize(CENT)


def _share(base_total: Decimal, part: Decimal, whole: Decimal) -> Decimal:
    """Доля стоимости в TJS, приходящаяся на часть суммы в валюте (последняя часть забирает остаток)."""
    if whole <= 0 or part >= whole:
        return base_total
    return (base_total * part / whole).quantize(CENT, rounding=ROUND_HALF_UP)


def _event(req, action, comment="", before=None, after=None):
    ApprovalEvent.objects.create(request=req, action=action, actor_id=current_user_id(), comment=comment or "",
                                 amount_before=before, amount_after=after)


def _lock(request_id) -> PaymentRequest:
    """Проверяет видимость и блокирует заявку FOR UPDATE — первая блокировка любой команды."""
    if selectors.get_request(request_id) is None:
        raise not_found()
    return PaymentRequest.objects.select_for_update().get(pk=request_id)


def lock_request(request_id) -> PaymentRequest:
    """Для модуля accountable: та же первая блокировка заявки."""
    return _lock(request_id)


def ensure_open_approved(req) -> None:
    _open_approved(req)


def _refresh_statuses(req):
    approved = req.approved_amount
    if req.paid_net <= 0:
        req.payment_status = PaymentStatus.UNPAID
    elif approved is None or req.paid_net > approved:
        req.payment_status = PaymentStatus.OVERPAID
    elif req.paid_net == approved:
        req.payment_status = PaymentStatus.PAID
    else:
        req.payment_status = PaymentStatus.PARTIALLY_PAID
    allocations = list(DocumentAllocation.objects.filter(request=req).exclude(status=V.REJECTED)
                       .select_related("document"))
    if req.verification_requested_at and not any(a.status == V.PENDING_VERIFICATION for a in allocations):
        req.verification_requested_at, req.verification_requested_by_id = None, None
    receipts = [a for a in allocations if a.confirms_receipt]
    target = req.paid_net if req.paid_net > 0 else (approved or req.requested_amount)
    registered = sum((a.amount for a in receipts), ZERO)
    if any(a.status == V.DISCREPANCY for a in allocations):
        req.document_status = DocumentStatus.DISCREPANCY
    elif not allocations:
        req.document_status = DocumentStatus.NONE
    elif req.recognized_total >= target and all(a.status == V.VERIFIED for a in allocations):
        req.document_status = DocumentStatus.VERIFIED
    elif registered >= target:
        req.document_status = DocumentStatus.COMPLETE
    else:
        req.document_status = DocumentStatus.PARTIAL


# ---------------------------------------------------------------- подотчёт (регистрирует модуль accountable)

_accountable_available: Callable | None = None   # fn(request, money_account_id) -> Decimal
_close_checks: list[Callable] = []                # fn(request) -> list[str] (коды причин)
_fund_outflow: Callable | None = None             # fn(request) -> Decimal: выдано под отчёт и не возвращено


def register_accountable_gateway(available: Callable, outflow: Callable) -> None:
    global _accountable_available, _fund_outflow
    _accountable_available, _fund_outflow = available, outflow


def register_close_check(fn: Callable) -> None:
    if fn not in _close_checks:
        _close_checks.append(fn)


# ---------------------------------------------------------------- создание и правка

def _validate_header(data, req=None):
    category = expense_selectors.get_category(data.get("expense_category_id") or (req and req.expense_category_id))
    if category is None or not category.is_active:
        raise err("unknown_category", "Категория расхода не найдена")
    project_id = data["project_id"] if "project_id" in data else (req and req.project_id)
    budget_item = data.get("budget_item") or (req.budget_item if req else "") or category.budget_item
    if category.kind == "PROJECT" and not project_id:
        raise err("project_required", "Для расхода проекта укажите проект")
    if project_id:
        if not project_selectors.is_open_for_requests(project_id):
            raise err("project_not_open", "Проект недоступен для заявок")
        if not budget_item:
            raise err("budget_item_required", "Укажите статью бюджета")
    else:
        budget_item = ""
    supplier_id = data["supplier_id"] if "supplier_id" in data else (req and req.supplier_id)
    if supplier_id and counterparty_selectors.get_supplier(supplier_id) is None:
        raise err("unknown_supplier", "Поставщик не найден")
    return category, project_id, budget_item, supplier_id


def _replace_items(req, items):
    PaymentRequestItem.objects.filter(request=req).delete()
    for pos, item in enumerate(items or [], start=1):
        qty, price = Decimal(str(item["quantity"])), _amount(item["price"], "price")
        PaymentRequestItem.objects.create(
            request=req, position=pos, name=item["name"], manufacturer=item.get("manufacturer", ""),
            model=item.get("model", ""), quantity=qty, unit=item.get("unit", ""), price=price,
            total=(qty * price).quantize(CENT, rounding=ROUND_HALF_UP))


@transaction.atomic
def create_request(data: dict, idempotency_key: str):
    found = PaymentRequest.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        if found.initiator_id != current_user_id():
            raise err("idempotency_conflict", "Ключ идемпотентности уже использован", status=409)
        return found, False
    category, project_id, budget_item, supplier_id = _validate_header(data)
    uid = current_user_id()
    # Ответственного назначает только директор; иначе ответственный — сам инициатор.
    responsible_id = data.get("responsible_id") if _is_ceo() and data.get("responsible_id") else uid
    try:
        with transaction.atomic():
            req = PaymentRequest.objects.create(
                number=next_number("payment_request"), initiator_id=uid,
                responsible_id=responsible_id, project_id=project_id, budget_item=budget_item,
                expense_category=category, supplier_id=supplier_id, purpose=data["purpose"],
                currency=(data.get("currency") or BASE).upper(),
                requested_amount=_amount(data["requested_amount"], "requested_amount"),
                due_date=data.get("due_date"), priority=data.get("priority") or "NORMAL",
                comment=data.get("comment", ""), idempotency_key=idempotency_key)
    except IntegrityError as exc:
        raise err("idempotency_conflict", "Ключ идемпотентности уже использован", status=409) from exc
    _replace_items(req, data.get("items"))
    _event(req, "CREATED", after=req.requested_amount)
    audit.record("request.created", object_type="payment_request", object_id=req.pk, data={"number": req.number})
    return req, True


@transaction.atomic
def update_request(request_id, data: dict):
    req = _lock(request_id)
    if req.initiator_id != current_user_id() or req.approval_status not in EDITABLE:
        raise err("not_editable", "Изменять можно только свой черновик или возвращённую заявку", status=409)
    category, project_id, budget_item, supplier_id = _validate_header(data, req)
    req.expense_category, req.project_id = category, project_id
    req.budget_item, req.supplier_id = budget_item, supplier_id
    for field in ("purpose", "due_date", "priority", "comment"):
        if field in data:
            setattr(req, field, data[field])
    if "currency" in data:
        req.currency = data["currency"].upper()
    if "requested_amount" in data:
        req.requested_amount = _amount(data["requested_amount"], "requested_amount")
    req.save()
    if "items" in data:
        _replace_items(req, data["items"])
    audit.record("request.updated", object_type="payment_request", object_id=req.pk,
                 data={"fields": sorted(data.keys())})
    return req


# ---------------------------------------------------------------- согласование

@transaction.atomic
def submit(request_id):
    req = _lock(request_id)
    if req.initiator_id != current_user_id():
        raise not_found()
    if req.approval_status == ApprovalStatus.SUBMITTED:
        return req
    if req.approval_status not in EDITABLE:
        raise err("invalid_state", "Отправить можно черновик или возвращённую заявку", status=409)
    req.approval_status = ApprovalStatus.SUBMITTED
    req.save(update_fields=["approval_status"])
    _event(req, "SUBMITTED")
    audit.record("request.submitted", object_type="payment_request", object_id=req.pk)
    return req


@transaction.atomic
def withdraw(request_id):
    req = _lock(request_id)
    if req.initiator_id != current_user_id():
        raise not_found()
    if req.approval_status != ApprovalStatus.SUBMITTED:
        raise err("invalid_state", "Отозвать можно только отправленную заявку", status=409)
    req.approval_status = ApprovalStatus.DRAFT
    req.save(update_fields=["approval_status"])
    _event(req, "WITHDRAWN")
    audit.record("request.withdrawn", object_type="payment_request", object_id=req.pk)
    return req


def _decide(request_id, status, action, comment):
    _require_ceo()
    req = _lock(request_id)
    if req.approval_status == status:
        return req
    if req.approval_status != ApprovalStatus.SUBMITTED:
        raise err("invalid_state", "Решение принимается по отправленной заявке", status=409)
    if not (comment or "").strip():
        raise err("reason_required", "Укажите причину")
    req.approval_status = status
    req.save(update_fields=["approval_status"])
    _event(req, action, comment)
    audit.record(f"request.{action.lower()}", object_type="payment_request", object_id=req.pk,
                 data={"comment": comment})
    return req


@transaction.atomic
def return_for_rework(request_id, comment):
    return _decide(request_id, ApprovalStatus.RETURNED, "RETURNED", comment)


@transaction.atomic
def reject(request_id, reason):
    return _decide(request_id, ApprovalStatus.REJECTED, "REJECTED", reason)


def _base_rate(currency) -> Decimal:
    rate = treasury.get_rate(current_company_id(), currency, business_today())
    if rate is None:
        raise err("fx_rate_required", "Не задан курс валюты заявки")
    return rate


def _check_budget(req, amount, allow_overrun, overrun_reason):
    """Бюджетный контроль (решение №28). Возвращает предупреждения. Блокирует строку бюджета — после заявки."""
    if not req.project_id:
        return []
    amount_base = (amount * req.base_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    check = project_services.check_budget(req.project_id, req.budget_item, amount_base, exclude_request_id=req.pk)
    if check.state == "EXCEEDED":
        already = project_services.approved_overrun_amount(req.project_id, req.budget_item, req.pk)
        if already < check.overrun:
            if not allow_overrun:
                raise DomainError("budget_exceeded", "Превышение бюджета требует разрешения генерального директора",
                                  status=422, details={"budget_item": req.budget_item})
            project_services.approve_overrun(project_id=req.project_id, budget_item=req.budget_item,
                                             amount=check.overrun - already, reason=overrun_reason,
                                             payment_request_id=req.pk)
        req.budget_overrun = True
        return ["budget_exceeded_approved"]
    return ["budget_warning_threshold"] if check.state == "WARN" else []


def _fund_spent(req) -> Decimal:
    """Сколько денег по заявке покинуло фонд валюты: прямые оплаты − возвраты в фонд + выданное под отчёт."""
    direct = sum((p.amount for p in selectors.active_payments(request=req) if p.source_kind in FUND_KINDS), ZERO)
    back = sum((r.amount for r in selectors.active_refunds(request=req) if r.target_kind in FUND_KINDS), ZERO)
    return direct - back + (_fund_outflow(req) if _fund_outflow else ZERO)


def _accountable_outstanding(req) -> Decimal:
    """Выдано под отчёт по заявке, не возвращено и ещё не израсходовано на оплаты из подотчёта."""
    if not _fund_outflow:
        return ZERO
    spent = sum((p.amount for p in selectors.active_payments(request=req) if p.source_kind == "ACCOUNTABLE"), ZERO)
    back = sum((r.amount for r in selectors.active_refunds(request=req) if r.target_kind == "ACCOUNTABLE"), ZERO)
    return max(ZERO, _fund_outflow(req) - spent + back)


def _mirror_reserve(req, kind, payment, refund_row, entry_id):
    company_id, uid = current_company_id(), current_user_id()
    if kind == "PAYMENT" and payment.source_kind in FUND_KINDS:
        # D-28: как и при возврате (D-26), резерв восстанавливается только на ту часть сторно, на которую
        # отток по заявке опустился ниже утверждённой суммы. Сторнированная оплата уже исключена из оттока.
        spent_after = _fund_spent(req)
        restore = (max(ZERO, req.approved_amount - spent_after)
                   - max(ZERO, req.approved_amount - (spent_after + payment.amount)))
        if restore <= 0:
            return []
        restored = treasury.restore_reservation(
            company_id=company_id, actor_id=uid, payment_request_id=req.pk, amount=restore,
            reason=f"Сторно оплаты по заявке №{req.number}", entry_id=entry_id)
        if restored is None:  # активного резерва нет (заявка открыта повторно) — пересчёт от фактического оттока
            return _reserve(req, allow_unfunded=True)
        # D-33: после повторного открытия initial_amount резерва меньше утверждённой суммы, и
        # restore_reservation упирается в него — тогда резерв пересчитывается от фактического оттока.
        if restored.amount < req.approved_amount - spent_after:
            return _reserve(req, allow_unfunded=True)
    elif kind == "REFUND" and refund_row.target_kind in FUND_KINDS:
        treasury.consume_reservation(
            company_id=company_id, actor_id=uid, payment_request_id=req.pk, amount=refund_row.amount,
            reason=f"Сторно возврата поставщика по заявке №{req.number}", entry_id=entry_id)
    return []


def _reserve(req, allow_unfunded):
    """Резерв на неоплаченную утверждённую сумму — по фонду валюты (решение №6)."""
    company_id, uid = current_company_id(), current_user_id()
    treasury.release_reservation(company_id=company_id, actor_id=uid, payment_request_id=req.pk,
                                 reason="Пересчёт резерва")
    amount = req.approved_amount - _fund_spent(req)
    warnings = []
    if amount <= 0:
        return warnings
    mode = "FUNDED"
    if not treasury.has_sufficient_funds(company_id=company_id, currency=req.currency, amount=amount):
        if not allow_unfunded:
            raise DomainError("insufficient_free_funds",
                              "Свободных средств недостаточно: утвердите с будущим финансированием", status=422)
        mode = "FUTURE_FUNDING"
        warnings.append("free_funds_insufficient_future_funding")
    treasury.create_reservation(company_id=company_id, actor_id=uid, payment_request_id=req.pk,
                                currency=req.currency, amount=amount, funding_mode=mode)
    req.funding_mode = mode
    return warnings


@transaction.atomic
def approve(request_id, *, approved_amount=None, allow_unfunded=False, allow_budget_overrun=False,
            overrun_reason="", responsible_id=None, comment=""):
    """Утверждение — только CEO: бюджет → резерв по фонду валюты."""
    _require_ceo()
    req = _lock(request_id)
    if req.approval_status == ApprovalStatus.APPROVED:
        return req, []
    if req.approval_status != ApprovalStatus.SUBMITTED:
        raise err("invalid_state", "Утвердить можно только отправленную заявку", status=409)
    amount = _amount(approved_amount if approved_amount is not None else req.requested_amount, "approved_amount")
    req.base_rate = _base_rate(req.currency)
    req.approved_amount = amount
    if responsible_id:
        req.responsible_id = responsible_id
    warnings = _check_budget(req, amount, allow_budget_overrun, overrun_reason)
    warnings += _reserve(req, allow_unfunded)
    req.approval_status = ApprovalStatus.APPROVED
    req.approved_by_id, req.approved_at = current_user_id(), timezone.now()
    _refresh_statuses(req)
    req.save()
    _event(req, "APPROVED", comment, before=req.requested_amount, after=amount)
    audit.record("request.approved", object_type="payment_request", object_id=req.pk,
                 data={"amount": str(amount), "funding_mode": req.funding_mode, "warnings": warnings})
    return req, warnings


@transaction.atomic
def approve_additional(request_id, *, new_amount, allow_unfunded=False, allow_budget_overrun=False,
                       overrun_reason="", comment=""):
    """Дополнительное утверждение (увеличение суммы) — только CEO, с повторной проверкой бюджета и до-резервом."""
    _require_ceo()
    req = _lock(request_id)
    if req.approval_status != ApprovalStatus.APPROVED or req.is_closed:
        raise err("invalid_state", "Заявка не утверждена или закрыта", status=409)
    amount = _amount(new_amount, "new_amount")
    if amount <= req.approved_amount:
        raise err("invalid_amount", "Новая сумма должна быть больше утверждённой")
    if not (comment or "").strip():
        raise err("reason_required", "Укажите причину увеличения")
    before = req.approved_amount
    req.approved_amount = amount
    warnings = _check_budget(req, amount, allow_budget_overrun, overrun_reason)
    warnings += _reserve(req, allow_unfunded)
    _clear_additional(req)
    _refresh_statuses(req)
    req.save()
    _event(req, "APPROVED_ADDITIONAL", comment, before=before, after=amount)
    audit.record("request.approved_additional", object_type="payment_request", object_id=req.pk,
                 data={"before": str(before), "after": str(amount)})
    return req, warnings


# ---------------------------------------------------------------- заявки по графику регулярных платежей

@transaction.atomic
def create_scheduled(*, idempotency_key: str, data: dict, basis: str):
    """Заявка по утверждённому графику (вызывает только модуль recurring, в контексте CEO, утвердившего график).
    Возвращает (заявка, утверждена автоматически, пояснение). Автоутверждение — обычная команда approve со всеми
    проверками; если она невозможна без отдельного решения (бюджет, свободные средства, курс), заявка остаётся
    SUBMITTED и ждёт директора."""
    _require_ceo()
    req, created = create_request(data, idempotency_key)
    if not created:
        return req, req.approval_status == ApprovalStatus.APPROVED, ""
    req.approval_status = ApprovalStatus.SUBMITTED
    req.save(update_fields=["approval_status"])
    _event(req, "SUBMITTED", "Сформирована автоматически по графику регулярных платежей")
    try:
        with transaction.atomic():
            approve(req.pk, comment=basis)
    except DomainError as exc:
        note = f"Автоутверждение невозможно ({exc.code}): требуется решение генерального директора"
        _event(req, "AUTO_APPROVAL_SKIPPED", note)
        return PaymentRequest.objects.get(pk=req.pk), False, note
    return PaymentRequest.objects.get(pk=req.pk), True, ""


@transaction.atomic
def change_scheduled_amount(request_id, *, new_amount, limit, reason):
    """Изменение суммы заявки, созданной по графику. В пределах лимита графика заявка остаётся утверждённой
    (бюджет и резерв пересчитываются); выше лимита — новое решение CEO: неоплаченная заявка возвращается на
    утверждение, по оплаченной создаётся запрос дополнительного утверждения."""
    req = _lock(request_id)
    if not (current_role() == "CEO" or current_user_id() == req.responsible_id):
        raise not_found()
    _open_approved(req)
    amount = _amount(new_amount, "amount")
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину изменения суммы")
    if amount == req.approved_amount:
        return req, "UNCHANGED"
    if amount < req.paid_net:
        raise err("invalid_amount", "Сумма меньше уже оплаченного")
    if req.additional_requested_amount is not None:
        raise err("invalid_state", "По заявке уже есть запрос дополнительного утверждения", status=409)
    before = req.approved_amount
    within = amount <= limit
    if within:
        # Лимит графика — действующее решение CEO, поэтому пересчёт бюджета и резерва выполняется от его имени.
        # Ответственный не узнаёт ни остаток фонда, ни причину отказа: при нехватке — обычный путь к директору.
        try:
            with rls_context(current_company_id(), current_user_id(), "CEO"):
                req.approved_amount = amount
                _check_budget(req, amount, False, "")
                _reserve(req, allow_unfunded=False)
        except DomainError:
            req.refresh_from_db()
            within = False
    if within:
        _refresh_statuses(req)
        req.save()
        _event(req, "SCHEDULE_AMOUNT_CHANGED", reason, before=before, after=amount)
        audit.record("request.schedule_amount_changed", object_type="payment_request", object_id=req.pk,
                     data={"before": str(before), "after": str(amount), "reason": reason})
        return req, "APPROVED"
    if req.paid_total > 0 or req.recognized_total > 0 or _fund_spent(req) > 0:
        return request_additional_approval(req.pk, new_amount=amount, reason=reason), "ADDITIONAL_REQUESTED"
    with rls_context(current_company_id(), current_user_id(), "CEO"):  # снятие резерва — служебный шаг
        treasury.release_reservation(company_id=current_company_id(), actor_id=current_user_id(),
                                     payment_request_id=req.pk, reason="Сумма выше лимита графика: новое утверждение")
    req.requested_amount, req.approved_amount = amount, None
    req.approval_status, req.approved_by_id, req.approved_at = ApprovalStatus.SUBMITTED, None, None
    req.funding_mode = ""
    _refresh_statuses(req)
    req.save()
    _event(req, "RESUBMITTED", reason, before=before, after=amount)
    audit.record("request.schedule_amount_over_limit", object_type="payment_request", object_id=req.pk,
                 data={"before": str(before), "requested": str(amount), "limit": str(limit), "reason": reason})
    return req, "SUBMITTED"


def _clear_additional(req):
    req.additional_requested_amount = None
    req.additional_requested_by_id = None
    req.additional_requested_at = None
    req.additional_request_reason = ""


@transaction.atomic
def request_additional_approval(request_id, *, new_amount, reason):
    """Запрос директору на увеличение утверждённой суммы (ТЗ п. 13). Проводок и резерва не создаёт:
    до решения CEO оплата сверх утверждённого по-прежнему отклоняется."""
    req = _lock(request_id)
    role, uid = current_role(), current_user_id()
    payer = role == "CASHIER" and selectors.active_payments(request=req, paid_by_id=uid).exists()
    if not (role == "CEO" or uid in (req.initiator_id, req.responsible_id) or payer):
        raise not_found()
    _open_approved(req)
    amount = _amount(new_amount, "new_amount")
    if amount <= req.approved_amount:
        raise err("invalid_amount", "Новая сумма должна быть больше утверждённой")
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину увеличения")
    if req.additional_requested_amount == amount and req.additional_request_reason == reason.strip():
        return req
    req.additional_requested_amount, req.additional_request_reason = amount, reason.strip()
    req.additional_requested_by_id, req.additional_requested_at = uid, timezone.now()
    req.save()
    _event(req, "ADDITIONAL_REQUESTED", reason, before=req.approved_amount, after=amount)
    audit.record("request.additional_requested", object_type="payment_request", object_id=req.pk,
                 data={"approved": str(req.approved_amount), "requested": str(amount), "reason": reason})
    return req


@transaction.atomic
def decline_additional(request_id, reason):
    """Отказ директора в увеличении суммы: утверждённая сумма и резерв не меняются."""
    _require_ceo()
    req = _lock(request_id)
    if req.additional_requested_amount is None:
        raise err("invalid_state", "Запроса на дополнительное утверждение нет", status=409)
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину")
    asked = req.additional_requested_amount
    _clear_additional(req)
    req.save()
    _event(req, "ADDITIONAL_DECLINED", reason, before=asked, after=req.approved_amount)
    audit.record("request.additional_declined", object_type="payment_request", object_id=req.pk,
                 data={"requested": str(asked), "reason": reason})
    return req


@transaction.atomic
def submit_for_verification(request_id):
    """Ответственный сообщает, что документы приложены: заявка попадает в очередь проверки. Проводок нет."""
    req = _lock(request_id)
    if not _can_register(req):
        raise not_found()
    _open_approved(req)
    pending = DocumentAllocation.objects.filter(request=req, status=V.PENDING_VERIFICATION).exists()
    if not pending:
        raise err("no_documents_to_verify", "Нет документов, ожидающих проверки", status=409)
    if req.verification_requested_at is not None:
        return req
    req.verification_requested_at, req.verification_requested_by_id = timezone.now(), current_user_id()
    req.save(update_fields=["verification_requested_at", "verification_requested_by"])
    _event(req, "SUBMITTED_FOR_VERIFICATION")
    audit.record("request.submitted_for_verification", object_type="payment_request", object_id=req.pk)
    return req


@transaction.atomic
def reopen(request_id, reason):
    """Повторное открытие закрытой заявки — только CEO, с причиной. Резерв на неоплаченную утверждённую сумму
    восстанавливается по фонду валюты; при нехватке свободных средств — как обязательство с будущим
    финансированием (предупреждение), а не как обеспеченный резерв."""
    _require_ceo()
    req = _lock(request_id)
    if not req.is_closed:
        raise err("invalid_state", "Заявка не закрыта", status=409)
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину повторного открытия")
    previous = {"closed_at": req.closed_at and req.closed_at.isoformat(), "closed_by": str(req.closed_by_id),
                "mode": req.close_mode}
    req.is_closed, req.closed_at, req.closed_by_id, req.close_mode = False, None, None, ""
    warnings = _reserve(req, allow_unfunded=True)
    _refresh_statuses(req)
    req.save()
    _event(req, "REOPENED", reason)
    audit.record("request.reopened", object_type="payment_request", object_id=req.pk,
                 data={"reason": reason, "previous": previous, "warnings": warnings})
    return req, warnings


@transaction.atomic
def assign(request_id, responsible_id):
    """Назначение ответственного по заявке — только CEO; ответственный должен быть сотрудником компании."""
    _require_ceo()
    req = _lock(request_id)
    if req.is_closed or req.approval_status in (ApprovalStatus.REJECTED, ApprovalStatus.CANCELLED):
        raise err("request_closed", "Заявка закрыта", status=409)
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=responsible_id, company_id=req.company_id, is_active=True).first()
    if user is None:
        raise not_found()
    if req.responsible_id == user.pk:
        return req
    if _blockers_accountable(req):
        raise err("unreturned_accountable_funds", "Сначала закройте подотчёт прежнего ответственного", status=409)
    before, req.responsible_id = req.responsible_id, user.pk
    req.save(update_fields=["responsible"])
    _event(req, "ASSIGNED")
    audit.record("request.assigned", object_type="payment_request", object_id=req.pk,
                 data={"from": str(before), "to": str(user.pk)})
    return req


def _blockers_accountable(req) -> list[str]:
    reasons = []
    for check in _close_checks:
        reasons += check(req)
    return reasons


@transaction.atomic
def cancel(request_id, reason=""):
    req = _lock(request_id)
    if req.approval_status == ApprovalStatus.CANCELLED:
        return req
    before_approval = req.approval_status in (ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED, ApprovalStatus.RETURNED)
    if not (_is_ceo() or (before_approval and req.initiator_id == current_user_id())):
        raise not_found()
    if req.is_closed or req.approval_status == ApprovalStatus.REJECTED:
        raise err("invalid_state", "Заявка закрыта или отклонена", status=409)
    if req.paid_net > 0 or req.recognized_total > 0 or _blockers_accountable(req):
        raise err("unreturned_funds", "Отмена запрещена: по заявке есть невозвращённые суммы или признанный расход",
                  status=409)
    treasury.release_reservation(company_id=current_company_id(), actor_id=current_user_id(),
                                 payment_request_id=req.pk, reason="Отмена заявки")
    req.approval_status = ApprovalStatus.CANCELLED
    req.save(update_fields=["approval_status"])
    _event(req, "CANCELLED", reason)
    audit.record("request.cancelled", object_type="payment_request", object_id=req.pk, data={"reason": reason})
    return req


# ---------------------------------------------------------------- оплаты, возвраты, автозачёт

def _open_approved(req):
    if req.approval_status != ApprovalStatus.APPROVED:
        raise err("request_not_approved", "Операция возможна только по утверждённой заявке", status=409)
    if req.is_closed:
        raise err("request_closed", "Заявка закрыта", status=409)


def _supplier_id(req, supplier_id=None):
    sid = supplier_id or req.supplier_id
    if not sid or counterparty_selectors.get_supplier(sid) is None:
        raise err("supplier_required", "Укажите поставщика (получателя оплаты)")
    return sid


def _offset(req):
    """SUP_OFFSET: Дт 2010 / Кт 1210 на min(сальдо 1210, сальдо 2010) по заявке, в той же транзакции."""
    amount = min(req.prepaid, req.payable)
    if amount <= 0:
        return None
    debit_base = _share(req.payable_base, amount, req.payable)
    credit_base = _share(req.prepaid_base, amount, req.prepaid)
    common = {"currency": req.currency, "counterparty_id": _supplier_id(req), "payment_request_id": req.pk,
              "project_id": req.project_id}
    lines = [Line("2010", "DEBIT", amount, amount_base=debit_base, **common),
             Line("1210", "CREDIT", amount, amount_base=credit_base, **common)]
    diff = credit_base - debit_base  # валютный долг погашен по иной стоимости (ACCOUNTING_RULES §5.2)
    if diff > 0:
        lines.append(Line("6050", "DEBIT", diff))
    elif diff < 0:
        lines.append(Line("4030", "CREDIT", -diff))
    seq = SupplierOffset.objects.filter(request=req).count() + 1
    entry = ledger.post_entry(
        company_id=req.company_id, actor_id=current_user_id(), operation_type="SUP_OFFSET",
        entry_date=business_today(), lines=lines, idempotency_key=f"request:{req.pk}:offset:{seq}",
        source_type="payment_request", source_id=req.pk, description=f"Зачёт аванса по заявке №{req.number}")
    SupplierOffset.objects.create(request=req, seq=seq, amount=amount, entry=entry)
    req.offset_total += amount
    req.prepaid_base -= credit_base
    req.payable_base -= debit_base
    return entry


def _can_pay(req, account) -> bool:
    role, uid = current_role(), current_user_id()
    if role == "CEO":
        return True
    if account.responsible_user_id != uid:
        return False
    if role == "CASHIER":
        return account.kind == "OFFICE_CASH"
    # Бухгалтер и прочие — только по своим или назначенным заявкам, из банка (назначенного) или своего подотчёта.
    return uid in (req.initiator_id, req.responsible_id) and account.kind in ("BANK", "ACCOUNTABLE")


@transaction.atomic
def pay(request_id, *, money_account_id, amount, idempotency_key, paid_on=None, supplier_id=None,
        performed_outside_platform=False, violation_reason="", confirm_not_duplicate=False, comment=""):
    """Оплата по утверждённой заявке: Дт 1210 / Кт деньги. Расход не признаётся (решение №37)."""
    found = Payment.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        if str(found.request_id) != str(request_id) or found.amount != Decimal(str(amount)):
            raise err("idempotency_conflict", "Ключ идемпотентности уже использован", status=409)
        return found, PaymentRequest.objects.get(pk=found.request_id), []
    req = _lock(request_id)
    found = Payment.objects.filter(idempotency_key=idempotency_key).first()  # повтор, прошедший параллельно
    if found:
        return found, req, []
    _open_approved(req)
    amount = _amount(amount)
    uid, company_id = current_user_id(), current_company_id()
    try:
        account = treasury_selectors.get_account(company_id, uid, money_account_id)
    except DomainError as exc:
        raise not_found() from exc
    if account.kind not in PAY_OP or not _can_pay(req, account):
        raise not_found()
    if account.currency != req.currency:
        raise err("currency_mismatch", "Валюта счёта не совпадает с валютой заявки")
    paid_on = paid_on or business_today()
    if paid_on > business_today():
        raise err("invalid_date", "Дата оплаты не может быть в будущем")
    sid = _supplier_id(req, supplier_id)
    warnings = ["paid_without_document"]
    committed = req.paid_net
    if account.kind != "ACCOUNTABLE":
        # D-22: выданное под отчёт по этой заявке и ещё не израсходованное (не возвращённое) уже покинуло
        # фонд в счёт утверждённой суммы — прямая оплата из кассы/банка его учитывает.
        committed += _accountable_outstanding(req)
    over = committed + amount > req.approved_amount
    if over:
        # Оплата сверх утверждённого отклоняется; фактически произведённая вне платформы — регистрируется
        # с предупреждением (ТЗ п. 13): реальные операции не скрываются.
        if not performed_outside_platform or not (violation_reason or "").strip():
            raise err("exceeds_approved_amount", "Сумма превышает утверждённую: нужно дополнительное утверждение")
        warnings.append("limit_violation_recorded")
    since = timezone.now() - DUPLICATE_WINDOW
    if selectors.active_payments(request=req, amount=amount, supplier_id=sid, created_at__gte=since).exists():
        if not confirm_not_duplicate or not (comment or "").strip():
            raise err("duplicate_suspected", "Похоже на повторную оплату: подтвердите и укажите комментарий",
                      status=409)
        warnings.append("duplicate_confirmed")
    if account.kind == "ACCOUNTABLE":
        if _accountable_available is None or _accountable_available(req, account.pk) < amount:
            raise err("accountable_funds_unavailable",
                      "Недостаточно средств, выданных под отчёт по этой заявке", status=409)
    entry = treasury.pay_from_account(
        company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount, counterparty_id=sid,
        payment_request_id=req.pk, operation_type=PAY_OP[account.kind], entry_date=paid_on,
        idempotency_key=f"request:{req.pk}:pay:{idempotency_key}", project_id=req.project_id, over_limit=over,
        description=f"Оплата по заявке №{req.number}")
    base = entry.lines.get(account_code="1210").amount_base
    payment = Payment.objects.create(
        request=req, amount=amount, currency=req.currency, amount_base=base, money_account_id=account.pk,
        source_kind=account.kind, supplier_id=sid, paid_by_id=uid, paid_on=paid_on, over_limit=over,
        violation_reason=violation_reason if over else "", duplicate_confirmed="duplicate_confirmed" in warnings,
        comment=comment, entry=entry, is_confidential=account.is_confidential, idempotency_key=idempotency_key)
    if account.kind in FUND_KINDS:  # из подотчёта резерв уже уменьшен при выдаче
        treasury.consume_reservation(company_id=company_id, actor_id=uid, payment_request_id=req.pk, amount=amount,
                                     reason=f"Оплата по заявке №{req.number}", entry_id=entry.pk)
    if not req.supplier_id:
        req.supplier_id = sid
    req.paid_total += amount
    req.paid_base += base
    req.prepaid_base += base
    req.has_over_limit = req.has_over_limit or over
    _offset(req)
    _refresh_statuses(req)
    req.save()
    audit.record("request.payment_over_limit" if over else "request.paid", object_type="payment_request",
                 object_id=req.pk, data={"payment_id": str(payment.pk), "over_limit": over,
                                         "violation_reason": violation_reason if over else ""})
    return payment, req, warnings


@transaction.atomic
def refund(request_id, *, money_account_id, amount, idempotency_key, received_on=None, comment=""):
    """Возврат от поставщика в пределах аванса (сальдо 1210): Дт деньги или 1100 / Кт 1210.
    Возврат по уже признанному расходу — только корректировкой, утверждённой директором."""
    found = SupplierRefund.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, PaymentRequest.objects.get(pk=found.request_id)
    req = _lock(request_id)
    found = SupplierRefund.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, req
    _open_approved(req)
    amount = _amount(amount)
    uid, company_id = current_user_id(), current_company_id()
    try:
        account = treasury_selectors.get_account(company_id, uid, money_account_id)
    except DomainError as exc:
        raise not_found() from exc
    if account.kind not in PAY_OP or not _can_pay(req, account):
        raise not_found()
    if account.currency != req.currency:
        raise err("currency_mismatch", "Валюта счёта не совпадает с валютой заявки")
    if amount > req.prepaid:
        raise err("refund_exceeds_prepaid",
                  "Возврат больше аванса поставщику; по признанному расходу нужна корректировка директора")
    received_on = received_on or business_today()
    base = _share(req.prepaid_base, amount, req.prepaid)
    to_accountable = account.kind == "ACCOUNTABLE"
    entry = treasury.receive_to_account(
        company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount,
        operation_type="SUP_REFUND_ACC" if to_accountable else "SUP_REFUND_CASH", entry_date=received_on,
        idempotency_key=f"request:{req.pk}:refund:{idempotency_key}",
        description=f"Возврат поставщика по заявке №{req.number}",
        source_type="payment_request", source_id=req.pk,
        credit_line=Line("1210", "CREDIT", amount, req.currency, amount_base=base, counterparty_id=_supplier_id(req),
                         payment_request_id=req.pk, project_id=req.project_id,
                         fx_rate_source=None if req.currency == BASE else "CARRYING"))
    row = SupplierRefund.objects.create(
        request=req, amount=amount, currency=req.currency, amount_base=base, money_account_id=account.pk,
        target_kind=account.kind, must_return_to_cash=to_accountable, received_by_id=uid, received_on=received_on,
        comment=comment, entry=entry, idempotency_key=idempotency_key)
    if not to_accountable:
        # D-26: резерв = неоплаченная утверждённая сумма. Возврат восстанавливает резерв только на ту часть,
        # на которую отток по заявке опустился ниже утверждённой суммы (после оплаты сверх лимита — меньше).
        spent_after = _fund_spent(req)
        restore = (max(ZERO, req.approved_amount - spent_after)
                   - max(ZERO, req.approved_amount - (spent_after + amount)))
        if restore > 0:
            treasury.restore_reservation(company_id=company_id, actor_id=uid, payment_request_id=req.pk,
                                         amount=restore, reason=f"Возврат поставщика по заявке №{req.number}",
                                         entry_id=entry.pk)
    req.refunded_total += amount
    req.paid_base -= base
    req.prepaid_base -= base
    _refresh_statuses(req)
    req.save()
    audit.record("request.supplier_refund", object_type="payment_request", object_id=req.pk,
                 data={"refund_id": str(row.pk), "must_return_to_cash": to_accountable})
    return row, req


# ---------------------------------------------------------------- документы и признание расхода

def _can_register(req, role=None, uid=None) -> bool:
    role, uid = role or current_role(), uid or current_user_id()
    if role == "CEO" or uid in (req.initiator_id, req.responsible_id):
        return True
    return role == "CASHIER" and Payment.objects.filter(request=req, paid_by_id=uid).exists()


# Соответствие видов документа заявки видам хранилища documents.
STORAGE_DOC_TYPE = {"ACCEPTANCE_ACT": "ACT", "RECEIPT_SLIP": "RECEIPT", "ACKNOWLEDGEMENT": "IOU",
                    "PAYROLL_SHEET": "OTHER"}


def _actor():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(pk=current_user_id())


def can_view_request_files(user, request_id) -> bool:
    """Права на файлы заявки = права на саму заявку (documents.access)."""
    return selectors.visible_requests_for(user.role, user.pk).filter(pk=request_id).exists()


def can_attach_to_request(user, request_id) -> bool:
    req = selectors.visible_requests_for(user.role, user.pk).filter(pk=request_id).first()
    return req is not None and _can_register(req, user.role, user.pk)


def ensure_document_access() -> None:
    """Регистрация прав на файлы заявок в модуле documents (идемпотентно)."""
    document_access.register("payment_request", can_view=can_view_request_files, can_attach=can_attach_to_request)


def _server_files(user, file_ids) -> list:
    """Файлы берутся только из хранилища: загружены этим пользователем (или видимы CEO), ещё не привязаны.
    Чужой, несуществующий и файл другой компании неразличимы (404)."""
    if not file_ids:
        raise err("file_required", "Прикрепите файл документа")
    if len(set(file_ids)) != len(file_ids):
        raise err("validation_error", "Файл указан дважды")
    files = [document_services.get_file(user, fid) for fid in file_ids]
    if any(f.document_id is not None for f in files):
        raise not_found()
    return files


def _find_duplicate(data, supplier_id, hashes=()):
    """Серверный контроль дубликатов: по содержимому файла (sha256 считает хранилище) и по реквизитам.
    Не зависит от того, видит ли пользователь первый документ; подробности совпадения не раскрываются."""
    qs = RequestDocument.objects.all()
    if hashes and (qs.filter(file_sha256__in=hashes).exists()
                   or any(document_selectors.content_registered(h) for h in hashes)):
        return True
    number = (data.get("number") or "").strip()
    return bool(number) and qs.filter(doc_type=data["doc_type"], number__iexact=number, supplier_id=supplier_id,
                                      document_date=data["document_date"]).exists()


@transaction.atomic
def register_document(request_id, data: dict, idempotency_key: str):
    """Регистрация документа (или распределение уже зарегистрированного — source_document_id). Проводок нет.

    Документ и файл живут в модуле documents: контрольную сумму, статус и остаток к распределению даёт сервер,
    от клиента принимаются только идентификаторы загруженных файлов (file_ids)."""
    found = DocumentAllocation.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, PaymentRequest.objects.get(pk=found.request_id)
    req = _lock(request_id)
    found = DocumentAllocation.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, req
    if req.is_closed or req.approval_status in (ApprovalStatus.REJECTED, ApprovalStatus.CANCELLED):
        raise err("request_closed", "Заявка закрыта", status=409)
    if not _can_register(req):
        raise not_found()
    ensure_document_access()
    uid = current_user_id()
    user = _actor()
    amount = _amount(data["amount"])
    source_id = data.get("source_document_id")
    confirms = data.get("confirms_receipt")
    if source_id:
        doc = RequestDocument.objects.select_for_update().filter(pk=source_id).first()
        if doc is None or not (_is_ceo() or doc.registered_by_id == uid):
            raise not_found()
        stored = StoredDocument.objects.filter(pk=doc.document_id).first()
        if stored is None:
            raise not_found()
        if stored.verification_status == "REJECTED":
            raise err("invalid_state", "Документ отклонён", status=409)
        if confirms is None:
            confirms = stored.confirms_receipt
    else:
        supplier_id = data.get("supplier_id") or req.supplier_id
        files = _server_files(user, data.get("file_ids") or [])
        if _find_duplicate(data, supplier_id, [f.sha256 for f in files]):
            raise err("duplicate_document", "Такой документ уже зарегистрирован", status=409)
        confirms = data["doc_type"] in RECEIPT_DOC_TYPES if confirms is None else bool(confirms)
        if confirms and data["doc_type"] not in RECEIPT_DOC_TYPES:
            raise err("document_does_not_confirm_receipt",
                      "Договор, счёт и платёжное поручение получение не подтверждают")
        total = _amount(data.get("document_amount") or amount, "document_amount")
        currency = (data.get("currency") or req.currency).upper()
        if currency != req.currency:
            raise err("currency_mismatch", "Валюта документа не совпадает с валютой заявки")
        number = (data.get("number") or "").strip()
        supplier = counterparty_selectors.get_supplier(supplier_id) if supplier_id else None
        if supplier_id and supplier is None:
            raise not_found()
        stored = document_services.register_document(
            user, doc_type=STORAGE_DOC_TYPE.get(data["doc_type"], data["doc_type"]), doc_date=data["document_date"],
            total_amount=total, currency=currency, number=number, supplier=supplier,
            received_on=data.get("received_on") if confirms else None, confirms_receipt=confirms,
            files=tuple(files))
        doc = RequestDocument.objects.create(
            document_id=stored.pk, file_sha256=stored.content_hash, doc_type=data["doc_type"], number=number,
            document_date=data["document_date"], supplier_id=supplier_id, amount=total, currency=currency,
            registered_by_id=uid)
    if doc.currency != req.currency:
        raise err("currency_mismatch", "Валюта документа не совпадает с валютой заявки")
    if confirms and doc.doc_type not in RECEIPT_DOC_TYPES:
        raise err("document_does_not_confirm_receipt",
                  "Договор, счёт и платёжное поручение получение не подтверждают")
    if DocumentAllocation.objects.filter(document=doc, request=req).exclude(status=V.REJECTED).exists():
        raise err("duplicate_document", "Документ уже привязан к этой заявке", status=409)
    if DocumentAllocation.objects.filter(document=doc, request=req).exists():
        raise err("invalid_state", "Документ по этой заявке отклонён", status=409)
    # Остаток документа считает и удерживает хранилище (блокировка документа + триггер БД):
    # один расход не распределяется дважды, в том числе между заявками.
    try:
        document_services.allocate(stored, target_type="payment_request", target_id=req.pk, amount=amount, user=user)
    except DomainError as exc:
        if exc.code == "allocation_exceeds_document":
            raise err("allocation_exceeds_document", "Сумма распределений превышает сумму документа") from exc
        raise
    alloc = DocumentAllocation.objects.create(document=doc, request=req, amount=amount, confirms_receipt=bool(confirms),
                                              received_on=data.get("received_on"), registered_by_id=uid,
                                              idempotency_key=idempotency_key)
    _refresh_statuses(req)
    req.save()
    audit.record("request.document_registered", object_type="payment_request", object_id=req.pk,
                 data={"allocation_id": str(alloc.pk), "doc_type": doc.doc_type})
    return alloc, req


def _sync_storage(alloc, result, comment):
    """Отражает результат проверки в хранилище: проверенный документ и его файлы неизменяемы;
    отклонённое распределение освобождает сумму документа."""
    stored = StoredDocument.objects.filter(pk=alloc.document.document_id).first()
    if stored is None:
        raise err("document_missing", "Документ не найден в хранилище", status=409)
    if result == V.VERIFIED:
        if stored.verification_status == "REJECTED":
            raise err("invalid_state", "Документ отклонён", status=409)
        if stored.verification_status == "REGISTERED":
            received = alloc.received_on if alloc.confirms_receipt else stored.received_on
            if stored.confirms_receipt and received is None:
                raise err("received_on_required", "Укажите подтверждённую дату получения товара или услуги")
            document_services.mark_verified(stored, verified_by=_actor(), received_on=received)
    elif result == V.REJECTED:
        row = stored.allocations.filter(target_type="payment_request", target_id=alloc.request_id).first()
        if row is not None:
            document_services.deallocate(row)
        if stored.verification_status == "REGISTERED" and not stored.allocations.exists():
            document_services.mark_rejected(stored, rejected_by=_actor(), reason=comment)


def _can_verify(req) -> bool:
    """CEO; бухгалтер — по своим и назначенным заявкам, кроме заявок с оплатами, которые он провёл сам
    (строгий вариант вопроса 43: такие документы проверяет директор)."""
    role, uid = current_role(), current_user_id()
    if role == "CEO":
        return True
    if role != "ACCOUNTANT" or uid not in (req.initiator_id, req.responsible_id):
        return False
    return not Payment.objects.filter(request=req, paid_by_id=uid).exists()


def _expense_line(req, amount, base) -> tuple[Line, str]:
    category = req.expense_category
    common = {"currency": req.currency, "amount_base": base, "payment_request_id": req.pk}
    if category.is_capital_asset or category.kind == "CAPITAL_ASSET":
        return Line("1500", "DEBIT", amount, expense_category_id=category.pk, project_id=req.project_id,
                    **common), "ASSET_RECOGNIZE"
    op = "EXPENSE_RECOGNIZE" if req.paid_net > 0 else "PURCHASE_ON_CREDIT"
    if req.project_id:
        account = "5020" if req.budget_item == "LABOR" else "5010"
        return Line(account, "DEBIT", amount, project_id=req.project_id, budget_item=req.budget_item,
                    expense_category_id=category.pk, **common), op
    return Line("6010", "DEBIT", amount, expense_category_id=category.pk, **common), op


def _recognize(req, alloc, fact_date):
    """Дт расход / Кт 2010 фактической датой (№27, №37); закрытый период → текущая дата, fact_date сохраняется."""
    if ExpenseRecognition.unscoped.filter(allocation=alloc).exists():
        raise err("already_recognized", "Расход по этому документу уже признан", status=409)
    if req.expense_category.kind == "SUPPLIER_ADVANCE":
        raise err("category_not_expense", "Категория «аванс поставщику» расход не признаёт")
    amount = alloc.amount
    if req.recognized_total + amount > max(req.approved_amount, req.paid_net):
        raise err("recognition_exceeds_approved", "Признаваемый расход превышает утверждённую и оплаченную сумму")
    company_id = req.company_id
    # Часть, покрытая авансом (1210), признаётся по стоимости аванса; неоплаченная — по курсу на дату факта.
    covered = min(amount, req.prepaid)
    base = _share(req.prepaid_base, covered, req.prepaid) if covered > 0 else ZERO
    if amount > covered:
        rate = treasury.get_rate(company_id, req.currency, fact_date)
        if rate is None:
            raise err("fx_rate_required", "Не задан курс валюты на дату получения")
        base += ((amount - covered) * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    entry_date = ledger_selectors.posting_date_for(company_id, fact_date)
    debit, op = _expense_line(req, amount, base)
    entry = ledger.post_entry(
        company_id=company_id, actor_id=current_user_id(), operation_type=op, entry_date=entry_date,
        fact_date=fact_date, idempotency_key=f"request:{req.pk}:recognize:{alloc.pk}",
        source_type="payment_request", source_id=req.pk, doc_confirmation="CONFIRMED",
        description=f"Признание расхода по заявке №{req.number}",
        lines=[debit, Line("2010", "CREDIT", amount, req.currency, amount_base=base,
                           counterparty_id=_supplier_id(req, alloc.document.supplier_id),
                           payment_request_id=req.pk, project_id=req.project_id)])
    rec = ExpenseRecognition.objects.create(
        request=req, allocation=alloc, amount=amount, currency=req.currency, amount_base=base,
        account_code=debit.account, fact_date=fact_date, entry_date=entry_date, entry=entry,
        recognized_by_id=current_user_id())
    req.recognized_total += amount
    req.recognized_base += base
    req.payable_base += base
    _offset(req)
    return rec, ["posted_in_current_period"] if entry_date != fact_date else []


@transaction.atomic
def verify_document(request_id, allocation_id, *, result, received_on=None, comment=""):
    """Проверка документа заявки. VERIFIED в той же транзакции признаёт расход; DISCREPANCY — без проводок."""
    req = _lock(request_id)
    if not _can_verify(req):
        raise not_found()
    alloc = DocumentAllocation.objects.select_for_update().filter(pk=allocation_id, request=req).first()
    if alloc is None:
        raise not_found()
    if result not in (V.VERIFIED, V.DISCREPANCY, V.REJECTED):
        raise err("invalid_result", "Недопустимый результат проверки")
    if alloc.status == result:
        return alloc, req, []
    if alloc.status == V.VERIFIED:
        raise err("already_recognized", "Документ уже проверен; исправление — только корректировкой", status=409)
    if alloc.status == V.REJECTED:
        raise err("invalid_state", "Документ отклонён", status=409)
    warnings = []
    if result == V.VERIFIED:
        _open_approved(req)
        if alloc.confirms_receipt:
            fact_date = received_on or alloc.received_on
            if fact_date is None:
                raise err("received_on_required", "Укажите подтверждённую дату получения товара или услуги")
            if fact_date > business_today():
                raise err("invalid_date", "Дата получения не может быть в будущем")
            alloc.received_on = fact_date
            _, warnings = _recognize(req, alloc, fact_date)
    elif not (comment or "").strip():
        raise err("reason_required", "Укажите причину")
    elif result == V.REJECTED and not (_is_ceo() or alloc.status == V.PENDING_VERIFICATION):
        raise not_found()  # решение по расхождению принимает директор
    _sync_storage(alloc, result, comment)
    alloc.status, alloc.comment = result, comment or ""
    alloc.verified_by_id, alloc.verified_at = current_user_id(), timezone.now()
    alloc.save()
    _refresh_statuses(req)
    req.save()
    audit.record("request.document_checked", object_type="payment_request", object_id=req.pk,
                 data={"allocation_id": str(alloc.pk), "result": result, "comment": comment})
    return alloc, req, warnings


# ---------------------------------------------------------------- сторно операций по корректировке

def _offset_bases(req) -> tuple[Decimal, Decimal]:
    """Чистые суммы зачёта в TJS по книге: (дебет 2010, кредит 1210) за вычетом уже снятого зачёта."""
    from apps.ledger.models import EntryLine

    entry_ids = list(SupplierOffset.objects.filter(request=req).values_list("entry_id", flat=True))
    debit = credit = ZERO
    for ln in EntryLine.unscoped.filter(company_id=req.company_id, entry_id__in=entry_ids,
                                        account_code__in=("2010", "1210")):
        sign = 1 if (ln.account_code, ln.side) in (("2010", "DEBIT"), ("1210", "CREDIT")) else -1
        if ln.account_code == "2010":
            debit += sign * ln.amount_base
        else:
            credit += sign * ln.amount_base
    return debit, credit


def _unoffset(req, amount, adjustment_id, key):
    """Снятие зачёта аванса: Дт 1210 / Кт 2010 на сумму, которую после сторно зачесть уже не из чего.
    Проводится тем же сторно (CORRECTION по утверждённой корректировке), стоимость — доля проведённого зачёта."""
    debit_total, credit_total = _offset_bases(req)
    payable_base = _share(debit_total, amount, req.offset_total)   # возвращается на 2010
    prepaid_base = _share(credit_total, amount, req.offset_total)  # возвращается на 1210
    common = {"currency": req.currency, "counterparty_id": _supplier_id(req), "payment_request_id": req.pk,
              "project_id": req.project_id}
    lines = [Line("1210", "DEBIT", amount, amount_base=prepaid_base, **common),
             Line("2010", "CREDIT", amount, amount_base=payable_base, **common)]
    diff = prepaid_base - payable_base  # зеркало курсовой разницы исходного зачёта
    if diff > 0:
        lines.append(Line("4030", "CREDIT", diff))
    elif diff < 0:
        lines.append(Line("6050", "DEBIT", -diff))
    seq = SupplierOffset.objects.filter(request=req).count() + 1
    entry = ledger.post_entry(
        company_id=req.company_id, actor_id=current_user_id(), operation_type="CORRECTION",
        entry_date=business_today(), lines=lines, idempotency_key=key, adjustment_id=adjustment_id,
        approved_by_id=current_user_id(), source_type="payment_request", source_id=req.pk,
        description=f"Снятие зачёта аванса по заявке №{req.number} (сторно операции)")
    SupplierOffset.objects.create(request=req, seq=seq, amount=-amount, entry=entry)
    req.offset_total -= amount
    req.prepaid_base += prepaid_base
    req.payable_base += payable_base
    return entry


def lock_for_reversal(entry) -> PaymentRequest | None:
    """Хук «перед сторно»: первая блокировка — заявка (канон §1.5), до денежных счетов и резерва."""
    kind = selectors.request_entry_kind(entry)
    if kind not in ("PAYMENT", "REFUND", "RECOGNITION"):
        return None
    request_id = selectors._request_id_of(entry, kind)
    return PaymentRequest.unscoped.select_for_update().filter(company_id=entry.company_id, pk=request_id).first()


def reversal_check(entry) -> None:
    """Можно ли сторнировать операцию заявки. Вызывается до проводки сторно, под блокировкой заявки."""
    kind = selectors.request_entry_kind(entry)
    if kind is None:
        return
    if kind in ("OFFSET", "OTHER"):
        raise err("not_reversible", "Зачёт аванса пересчитывается автоматически и отдельно не сторнируется",
                  status=409)
    _require_ceo()
    req = lock_for_reversal(entry)
    if req.is_closed:
        raise err("request_closed", "Заявка закрыта: сначала откройте её повторно", status=409)
    if req.approval_status != ApprovalStatus.APPROVED:
        raise err("request_not_approved", "Операция возможна только по утверждённой заявке", status=409)
    if OperationReversal.unscoped.filter(company_id=entry.company_id, original_entry_id=entry.pk).exists():
        raise err("already_reversed", "Операция уже сторнирована", status=409)
    if kind == "PAYMENT":
        payment = Payment.objects.get(entry_id=entry.pk)
        if req.paid_net - payment.amount < 0:
            raise err("refunds_exceed_payments",
                      "После сторно возвраты поставщика превысят оплаты: сначала сторнируйте возврат", status=409)


def on_entry_reversed(entry, reversal, adjustment_id, reason="") -> OperationReversal | None:
    """Обработчик «после сторно» (в той же транзакции, что и сторнирующая проводка): приводит показатели заявки
    в соответствие с книгой — оплачено, признано, сальдо 1210/2010, зачёт, резерв, статусы осей, занятость бюджета
    (она считается из этих же показателей). Исключение откатывает сторно целиком."""
    kind = selectors.request_entry_kind(entry)
    if kind not in ("PAYMENT", "REFUND", "RECOGNITION"):
        return None
    found = OperationReversal.unscoped.filter(company_id=entry.company_id, original_entry_id=entry.pk).first()
    if found:
        return found
    req = lock_for_reversal(entry)
    if req.is_closed or req.approval_status != ApprovalStatus.APPROVED:
        raise err("request_closed", "Заявка закрыта: сначала откройте её повторно", status=409)
    uid = current_user_id()
    row = {"request": req, "kind": kind, "original_entry": entry, "reversal_entry": reversal,
           "adjustment_id": adjustment_id, "reason": reason or "", "reversed_by_id": uid}
    target_offset = None
    if kind == "PAYMENT":
        payment = Payment.objects.get(entry_id=entry.pk)
        if req.paid_net - payment.amount < 0:
            raise err("refunds_exceed_payments",
                      "После сторно возвраты поставщика превысят оплаты: сначала сторнируйте возврат", status=409)
        row.update(payment=payment, amount=payment.amount, amount_base=payment.amount_base,
                   is_confidential=payment.is_confidential)
        target_offset = min(req.paid_net - payment.amount, req.recognized_total)
    elif kind == "REFUND":
        refund_row = SupplierRefund.objects.get(entry_id=entry.pk)
        row.update(refund=refund_row, amount=refund_row.amount, amount_base=refund_row.amount_base)
    else:
        rec = ExpenseRecognition.objects.select_related("allocation__document").get(entry_id=entry.pk)
        row.update(recognition=rec, amount=rec.amount, amount_base=rec.amount_base)
        target_offset = min(req.paid_net, req.recognized_total - rec.amount)
    # 1. Снять зачёт, которому после сторно не на что опираться (иначе 1210 или 2010 уйдёт в минус).
    unoffset_entry, unoffset_amount = None, ZERO
    if target_offset is not None and req.offset_total > target_offset:
        unoffset_amount = req.offset_total - target_offset
        unoffset_entry = _unoffset(req, unoffset_amount, adjustment_id, f"request:{req.pk}:unoffset:{entry.pk}")
    # 2. Показатели заявки — зеркало сторнирующей проводки.
    if kind == "PAYMENT":
        req.paid_total -= payment.amount
        req.paid_base -= payment.amount_base
        req.prepaid_base -= payment.amount_base
    elif kind == "REFUND":
        req.refunded_total -= refund_row.amount
        req.paid_base += refund_row.amount_base
        req.prepaid_base += refund_row.amount_base
    else:
        req.recognized_total -= rec.amount
        req.recognized_base -= rec.amount_base
        req.payable_base -= rec.amount_base
        alloc = rec.allocation
        # Документ, по которому расход признан ошибочно, из заявки выбывает; сумма документа освобождается,
        # чтобы его можно было распределить на верную заявку. Повторно к этой заявке он не привязывается.
        stored = StoredDocument.objects.filter(pk=alloc.document.document_id).first()
        storage_row = stored and stored.allocations.filter(target_type="payment_request",
                                                           target_id=req.pk).first()
        if storage_row is not None:
            document_services.deallocate(storage_row)
        alloc.status = V.REJECTED
        alloc.comment = f"Признание расхода сторнировано корректировкой: {reason}".strip()
        alloc.save(update_fields=["status", "comment"])
    saved = OperationReversal.objects.create(unoffset_entry=unoffset_entry, unoffset_amount=unoffset_amount, **row)
    # 3. Оставшийся аванс и долг снова зачитываются (например, сторно возврата увеличивает 1210).
    _offset(req)
    req.has_over_limit = selectors.active_payments(request=req, over_limit=True).exists()
    # 4. Резерв — зеркало исходного изменения: сторно оплаты из фонда возвращает резерв, сторно возврата
    #    в фонд снова уменьшает его. Оплата из подотчёта резерв не трогала (он уменьшен при выдаче) —
    #    деньги снова числятся за сотрудником, резерв восстановится при их сдаче в кассу.
    warnings = _mirror_reserve(req, kind, payment if kind == "PAYMENT" else None,
                               refund_row if kind == "REFUND" else None, reversal.pk)
    _refresh_statuses(req)
    req.save()
    _event(req, f"{kind}_REVERSED", reason, before=row["amount"], after=ZERO)
    audit.record("request.operation_reversed", object_type="payment_request", object_id=req.pk,
                 data={"kind": kind, "operation_id": str((row.get("payment") or row.get("refund")
                                                          or row.get("recognition")).pk),
                       "adjustment_id": str(adjustment_id), "reason": reason,
                       "unoffset": str(unoffset_amount), "warnings": warnings})
    return saved


def before_entry_reversal(entry, adjustment=None) -> None:
    """Точка подключения к adjustments: блокировка заявки в порядке канона и проверка допустимости.
    Для операций заявок допустимо только чистое сторно; верная операция затем вводится обычной командой."""
    if selectors.request_entry_kind(entry) is None:
        return
    if adjustment is not None and getattr(adjustment, "kind", "REVERSAL") != "REVERSAL":
        raise err("not_reversible", "Операция заявки исправляется сторно и повторным вводом, а не заменой проводки",
                  status=409)
    reversal_check(entry)


def after_entry_reversal(entry, reversal, adjustment) -> None:
    on_entry_reversed(entry, reversal, adjustment.pk, getattr(adjustment, "reason", ""))


@transaction.atomic
def reverse_operation(request_id, *, kind, operation_id, adjustment_id, reason):
    """Сторно оплаты, возврата поставщика или признания расхода по утверждённой директором корректировке —
    одна транзакция: заявка → сторнирующая проводка → пересчёт заявки. Только CEO.
    Используется обработчиком корректировок; сама команда через API не публикуется."""
    _require_ceo()
    req = _lock(request_id)
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину")
    model = {"PAYMENT": Payment, "REFUND": SupplierRefund, "RECOGNITION": ExpenseRecognition}.get(kind)
    target = model and model.objects.filter(pk=operation_id, request=req).select_related("entry").first()
    if target is None:
        raise not_found()
    entry = target.entry
    found = OperationReversal.objects.filter(original_entry=entry).first()
    if found:
        return found, req
    reversal_check(entry)
    reversal = ledger.reverse_entry(
        company_id=req.company_id, actor_id=current_user_id(), entry_id=entry.pk, adjustment_id=adjustment_id,
        idempotency_key=f"request:{req.pk}:reverse:{entry.pk}", reason=reason,
        entry_date=ledger_selectors.posting_date_for(req.company_id, entry.entry_date))
    saved = on_entry_reversed(entry, reversal, adjustment_id, reason)
    return saved, PaymentRequest.objects.get(pk=req.pk)


@transaction.atomic
def request_correction(request_id, *, kind, operation_id, reason, idempotency_key):
    """Запрос корректировки (сторно) оплаты, возврата поставщика или признанного расхода по заявке.
    Номер проводки не-директору не раскрывается: он находится на сервере по операции заявки. Запросить может
    директор, а бухгалтер и кассир — только по операциям, которые провели сами (правило модуля adjustments).
    Проводит сторно и пересчитывает заявку утверждение директора — одной транзакцией."""
    from apps.adjustments import services as adjustments

    req = selectors.get_request(request_id)
    if req is None:
        raise not_found()
    model = {"PAYMENT": Payment, "REFUND": SupplierRefund, "RECOGNITION": ExpenseRecognition}.get(kind)
    target = model and model.objects.filter(pk=operation_id, request=req).first()
    if target is None:
        raise not_found()
    if not (reason or "").strip():
        raise err("reason_required", "Укажите причину")
    if req.is_closed:
        raise err("request_closed", "Заявка закрыта: сначала директор должен открыть её повторно", status=409)
    adj = adjustments.request_adjustment(
        company_id=req.company_id, actor_id=current_user_id(), target_type="journal_entry",
        target_id=target.entry_id, reason=reason, idempotency_key=f"request:{req.pk}:correction:{idempotency_key}")
    audit.record("request.correction_requested", object_type="payment_request", object_id=req.pk,
                 data={"kind": kind, "operation_id": str(target.pk), "adjustment_id": str(adj.pk), "reason": reason})
    return adj


# ---------------------------------------------------------------- закрытие

def close_blockers(req) -> list[str]:
    """Что мешает закрытию (без учёта того, кто закрывает)."""
    reasons = []
    if req.approval_status != ApprovalStatus.APPROVED:
        reasons.append("request_not_approved")
    allocations = list(DocumentAllocation.objects.filter(request=req).select_related("document"))
    if any(a.status == V.DISCREPANCY for a in allocations):
        reasons.append("unresolved_discrepancy")
    if any(a.status == V.PENDING_VERIFICATION for a in allocations):
        reasons.append("documents_pending_verification")
    if req.prepaid > 0:
        reasons.append("paid_without_verified_documents_outstanding")
    if req.payable > 0:
        reasons.append("recognized_unpaid_outstanding")
    if req.payment_status == PaymentStatus.OVERPAID:
        reasons.append("over_limit_not_approved")
    if req.paid_net <= 0:
        reasons.append("nothing_paid")
    verified = {a.document.doc_type for a in allocations if a.status == V.VERIFIED}
    form = "NONCASH" if selectors.active_payments(request=req, source_kind="BANK").exists() else "CASH"
    need = expense_selectors.required_documents(req.expense_category_id, req.paid_base, form)
    has_alternative = bool(verified & set(need["alternatives"])) or (
        need["acknowledgement_allowed"] and "ACKNOWLEDGEMENT" in verified)
    if (set(need["required"]) - verified) or (need["alternatives"] and not has_alternative):
        reasons.append("missing_required_documents")
    if not any(a.status == V.VERIFIED and a.confirms_receipt for a in allocations):
        reasons.append("missing_required_documents")  # договор сам по себе не подтверждает получение
    reasons += _blockers_accountable(req)
    return sorted(set(reasons))


def can_self_close(req) -> bool:
    """Решение №7: бухгалтер закрывает сам только заявку ≤ лимита, без превышений и расхождений."""
    limit = selectors.self_close_limit()
    amount = selectors.occupancy_base(req)
    return (limit > 0 and ZERO < amount <= limit and not req.has_over_limit and not req.budget_overrun
            and req.document_status == DocumentStatus.VERIFIED)


def close_check(request_id) -> dict:
    req = selectors.get_request(request_id)
    if req is None or current_role() not in ("CEO", "ACCOUNTANT"):
        raise not_found()
    return {"blockers": close_blockers(req), "requires_ceo": not can_self_close(req)}


@transaction.atomic
def close(request_id):
    role = current_role()
    if role not in ("CEO", "ACCOUNTANT"):
        raise not_found()
    req = _lock(request_id)
    if req.is_closed:
        return req
    blockers = close_blockers(req)
    if blockers:
        audit.record_deferred("request.close_refused", object_type="payment_request", object_id=str(req.pk),
                              data={"blockers": blockers})
        raise DomainError("close_blocked", "Заявку нельзя закрыть", status=422, details={"blockers": blockers})
    if role != "CEO" and not can_self_close(req):
        audit.record_deferred("request.close_refused", object_type="payment_request", object_id=str(req.pk),
                              data={"blockers": ["self_close_limit_exceeded"]})
        raise DomainError("self_close_limit_exceeded", "Заявку закрывает генеральный директор", status=422)
    treasury.release_reservation(company_id=req.company_id, actor_id=current_user_id(), payment_request_id=req.pk,
                                 reason="Закрытие заявки")
    req.is_closed, req.closed_at, req.closed_by_id = True, timezone.now(), current_user_id()
    req.close_mode = CloseMode.CEO if role == "CEO" else CloseMode.ACCOUNTANT_SELF
    req.save()
    _event(req, "CLOSED")
    audit.record("request.closed", object_type="payment_request", object_id=req.pk, data={"mode": req.close_mode})
    return req

"""Команды подотчёта. Первая блокировка — заявка (канон §1.5); деньги двигает только treasury."""
import datetime as dt
from decimal import Decimal

from django.db import transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.models import CompanySettings
from apps.core.timeutils import business_today
from apps.requests import services as request_services
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

from . import selectors
from .models import AccountableIssue, AccountableReturn, MoveStatus

CENT = Decimal("0.01")


def err(code, message, status=422):
    return DomainError(code, message, status=status)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _amount(value) -> Decimal:
    if isinstance(value, float):
        raise err("invalid_amount", "float запрещён для денежных сумм")
    value = Decimal(str(value))
    if not value.is_finite() or value != value.quantize(CENT) or value <= 0:
        raise err("invalid_amount", "Сумма должна быть положительной, не более двух знаков")
    return value


def _status(transfer) -> str:
    return {"CREATED": MoveStatus.CREATED, "SENT": MoveStatus.SENT, "AWAITING_CONFIRMATION": MoveStatus.SENT,
            "RECEIVED": MoveStatus.RECEIVED, "DISCREPANCY": MoveStatus.DISCREPANCY,
            "CANCELLED": MoveStatus.CANCELLED}[transfer.status]


def _sync(row, transfer):
    row.status, row.received_amount = _status(transfer), transfer.received_amount
    row.save(update_fields=["status", "received_amount"])
    return row


@transaction.atomic
def issue(request_id, *, from_account_id, amount, idempotency_key, purpose="", report_due_on=None):
    """Выдача под отчёт ответственному по утверждённой заявке: OFFICE_CASH → ACCOUNTABLE через 1040.
    Выдаёт кассир (ответственный за кассу); директор может создать выдачу, отправляет её кассир."""
    if current_role() not in ("CEO", "CASHIER"):
        raise not_found()
    found = AccountableIssue.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found
    req = request_services.lock_request(request_id)
    found = AccountableIssue.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found
    request_services.ensure_open_approved(req)
    amount = _amount(amount)
    company_id, uid = current_company_id(), current_user_id()
    try:
        source = treasury_selectors.get_account(company_id, uid, from_account_id)
    except DomainError as exc:
        raise not_found() from exc
    if source.kind != "OFFICE_CASH":
        raise err("invalid_source", "Под отчёт выдаёт офисная касса")
    if source.currency != req.currency:
        raise err("currency_mismatch", "Валюта кассы не совпадает с валютой заявки")
    if amount > selectors.issue_cap(req):
        raise err("exceeds_approved_amount", "Выдача превышает неоплаченную утверждённую сумму заявки")
    account = treasury.ensure_accountable_account(company_id=company_id, user_id=req.responsible_id,
                                                  currency=req.currency)
    if report_due_on is None:
        settings = CompanySettings.objects.first()
        report_due_on = business_today() + dt.timedelta(days=settings.accountable_report_days if settings else 5)
    purpose = (purpose or "").strip() or f"Под отчёт по заявке №{req.number}"
    transfer = treasury.create_transfer(
        company_id=company_id, actor_id=uid, from_account_id=source.pk, to_account_id=account.pk, amount=amount,
        purpose=purpose, idempotency_key=f"accountable:issue:{idempotency_key}", payment_request_id=req.pk,
        kind="ADVANCE_ISSUE")
    if transfer.sender_id == uid:
        transfer = treasury.send_transfer(company_id=company_id, actor_id=uid, transfer_id=transfer.pk,
                                          idempotency_key=f"accountable:issue:{idempotency_key}:send")
    row = AccountableIssue.objects.create(
        request=req, employee_id=req.responsible_id, from_account_id=source.pk, money_account_id=account.pk,
        currency=req.currency, amount=amount, status=_status(transfer), transfer_id=transfer.pk, purpose=purpose,
        report_due_on=report_due_on, issued_by_id=uid, idempotency_key=idempotency_key)
    audit.record("accountable.issued", object_type="payment_request", object_id=req.pk,
                 data={"issue_id": str(row.pk), "status": row.status})
    return row


def _issue(issue_id) -> AccountableIssue:
    row = selectors.visible_issues().filter(pk=issue_id).first()
    if row is None:
        raise not_found()
    request_services.lock_request(row.request_id)
    return AccountableIssue.objects.select_for_update().get(pk=issue_id)


@transaction.atomic
def send_issue(issue_id, idempotency_key):
    row = _issue(issue_id)
    if row.status != MoveStatus.CREATED:
        return row
    transfer = treasury.send_transfer(company_id=row.company_id, actor_id=current_user_id(),
                                      transfer_id=row.transfer_id, idempotency_key=f"accountable:send:{row.pk}")
    row = _sync(row, transfer)
    audit.record("accountable.issue_sent", object_type="payment_request", object_id=row.request_id,
                 data={"issue_id": str(row.pk)})
    return row


@transaction.atomic
def confirm_issue(issue_id, idempotency_key, received_amount=None):
    """Сотрудник подтверждает фактически полученную сумму: Дт 1100 / Кт 1040."""
    row = _issue(issue_id)
    if row.employee_id != current_user_id():
        raise not_found()
    if row.status in (MoveStatus.RECEIVED, MoveStatus.DISCREPANCY):
        return row
    if row.status != MoveStatus.SENT:
        raise err("invalid_state", "Выдача не ожидает подтверждения", status=409)
    transfer = treasury.confirm_transfer(
        company_id=row.company_id, actor_id=current_user_id(), transfer_id=row.transfer_id,
        received_amount=row.amount if received_amount is None else Decimal(str(received_amount)),
        idempotency_key=f"accountable:confirm:{row.pk}")
    row = _sync(row, transfer)
    audit.record("accountable.issue_confirmed", object_type="payment_request", object_id=row.request_id,
                 data={"issue_id": str(row.pk), "status": row.status})
    return row


@transaction.atomic
def cancel_issue(issue_id):
    row = _issue(issue_id)
    if row.status == MoveStatus.CANCELLED:
        return row
    if row.status != MoveStatus.CREATED:
        raise err("invalid_state", "Отменить можно только неотправленную выдачу", status=409)
    transfer = treasury.cancel_transfer(company_id=row.company_id, actor_id=current_user_id(),
                                        transfer_id=row.transfer_id)
    row = _sync(row, transfer)
    audit.record("accountable.issue_cancelled", object_type="payment_request", object_id=row.request_id,
                 data={"issue_id": str(row.pk)})
    return row


@transaction.atomic
def return_funds(request_id, *, amount, idempotency_key, to_account_id=None):
    """Сотрудник сдаёт остаток (и возврат поставщика) кассиру: ACCOUNTABLE → OFFICE_CASH через 1040."""
    found = AccountableReturn.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found
    req = request_services.lock_request(request_id)
    found = AccountableReturn.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found
    uid, company_id = current_user_id(), current_company_id()
    last = AccountableIssue.objects.filter(request=req, employee_id=uid, status__in=selectors.DONE).first()
    if last is None:
        raise not_found()
    amount = _amount(amount)
    if amount > selectors.in_hand(req.pk, last.money_account_id):
        raise err("exceeds_accountable_balance", "Сумма больше остатка подотчёта по заявке")
    transfer = treasury.create_transfer(
        company_id=company_id, actor_id=uid, from_account_id=last.money_account_id,
        to_account_id=to_account_id or last.from_account_id, amount=amount,
        purpose=f"Возврат подотчёта по заявке №{req.number}", idempotency_key=f"accountable:return:{idempotency_key}",
        payment_request_id=req.pk, kind="ADVANCE_RETURN")
    transfer = treasury.send_transfer(company_id=company_id, actor_id=uid, transfer_id=transfer.pk,
                                      idempotency_key=f"accountable:return:{idempotency_key}:send")
    row = AccountableReturn.objects.create(
        request=req, employee_id=uid, money_account_id=last.money_account_id, to_account_id=transfer.to_account_id,
        receiver_id=transfer.receiver_id, currency=req.currency, amount=amount, status=_status(transfer),
        transfer_id=transfer.pk, idempotency_key=idempotency_key)
    audit.record("accountable.return_sent", object_type="payment_request", object_id=req.pk,
                 data={"return_id": str(row.pk)})
    return row


@transaction.atomic
def confirm_return(return_id, idempotency_key, received_amount=None):
    """Кассир подтверждает получение возврата: Дт 1020 / Кт 1040; резерв заявки восстанавливается."""
    row = selectors.visible_returns().filter(pk=return_id).first()
    if row is None or row.receiver_id != current_user_id():
        raise not_found()
    request_services.lock_request(row.request_id)
    row = AccountableReturn.objects.select_for_update().get(pk=return_id)
    if row.status in (MoveStatus.RECEIVED, MoveStatus.DISCREPANCY):
        return row
    transfer = treasury.confirm_transfer(
        company_id=row.company_id, actor_id=current_user_id(), transfer_id=row.transfer_id,
        received_amount=row.amount if received_amount is None else Decimal(str(received_amount)),
        idempotency_key=f"accountable:return-confirm:{row.pk}")
    row = _sync(row, transfer)
    audit.record("accountable.return_confirmed", object_type="payment_request", object_id=row.request_id,
                 data={"return_id": str(row.pk), "status": row.status})
    return row

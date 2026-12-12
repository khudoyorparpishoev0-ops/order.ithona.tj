"""Расчёты по подотчёту. Сотрудник видит только своё; кассир — выданное им и возвращённое ему; CEO — всё."""
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.timeutils import business_today
from apps.requests import selectors as request_selectors
from apps.treasury import selectors as treasury_selectors

from .models import AccountableIssue, AccountableReturn, MoveStatus

ZERO = Decimal("0.00")
IN_FLIGHT = (MoveStatus.SENT, MoveStatus.RECEIVED, MoveStatus.DISCREPANCY)
DONE = (MoveStatus.RECEIVED, MoveStatus.DISCREPANCY)


OPEN = (MoveStatus.CREATED, MoveStatus.SENT, MoveStatus.DISCREPANCY)
TRANSFER_STATUS = {"CREATED": MoveStatus.CREATED, "SENT": MoveStatus.SENT, "AWAITING_CONFIRMATION": MoveStatus.SENT,
                   "RECEIVED": MoveStatus.RECEIVED, "DISCREPANCY": MoveStatus.DISCREPANCY,
                   "CANCELLED": MoveStatus.CANCELLED}


def apply_transfer_state(info) -> None:
    """Переносит состояние передачи казначейства (TransferInfo, без счетов и участников) на выдачу/возврат."""
    status = TRANSFER_STATUS.get(info.status)
    if status is None:
        return
    for model in (AccountableIssue, AccountableReturn):
        model.unscoped.filter(company_id=info.company_id, transfer_id=info.id).exclude(
            status=status, received_amount=info.received_amount).update(
            status=status, received_amount=info.received_amount)


def on_transfer_event(event, info) -> None:
    """Слушатель treasury.hooks: вызывается в транзакции команды казначейства, поэтому статус выдачи не устаревает,
    даже если передачу подтвердили, отменили или разрешили расхождение напрямую через API казначейства."""
    if info.kind in ("ADVANCE_ISSUE", "ADVANCE_RETURN"):
        apply_transfer_state(info)


def sync_moves(request_id=None) -> None:
    """Страховка к слушателю: незавершённые строки сверяются с казначейством через независимый от роли селектор
    `treasury.selectors.transfer_states` (состояние без счетов и участников) перед расчётом и показом."""
    company_id = current_company_id()
    for model in (AccountableIssue, AccountableReturn):
        rows = model.unscoped.filter(company_id=company_id, status__in=OPEN)
        if request_id is not None:
            rows = rows.filter(request_id=request_id)
        rows = list(rows)
        if not rows:
            continue
        states = treasury_selectors.transfer_states(company_id, [r.transfer_id for r in rows])
        for row in rows:
            info = states.get(row.transfer_id)
            status = TRANSFER_STATUS.get(info.status) if info else None
            if status and (status, info.received_amount) != (row.status, row.received_amount):
                model.unscoped.filter(pk=row.pk).update(status=status, received_amount=info.received_amount)


def _sum(qs, field="amount"):
    return qs.aggregate(s=Sum(field))["s"] or ZERO


def _parts(request_id, account_id) -> dict:
    sync_moves(request_id)
    issues = AccountableIssue.unscoped.filter(request_id=request_id, money_account_id=account_id)
    returns = AccountableReturn.unscoped.filter(request_id=request_id, money_account_id=account_id)
    return {
        "received": _sum(issues.filter(status__in=DONE), "received_amount"),
        "paid": request_selectors.paid_from_account(request_id, account_id),
        "refunds": request_selectors.refunded_to_account(request_id, account_id),
        "returned": _sum(returns.exclude(status=MoveStatus.CANCELLED)),
        "withheld": _withheld(request_id, account_id),
    }


def _withheld(request_id, account_id) -> Decimal:
    """№84: долг по заявке, погашенный утверждённым CEO удержанием из зарплаты (Кт 1100)."""
    from apps.payroll import services as payroll_services

    return payroll_services.withheld_on(request_id, account_id)


def in_hand(request_id, account_id) -> Decimal:
    """Сколько денег по заявке сейчас на руках у сотрудника (включая возврат поставщика)."""
    p = _parts(request_id, account_id)
    return p["received"] - p["paid"] + p["refunds"] - p["returned"] - p["withheld"]


def must_return(request_id, account_id) -> Decimal:
    """Возврат поставщика, ещё не сданный кассиру: на другую оплату не используется (ТЗ п. 15)."""
    p = _parts(request_id, account_id)
    return max(p["refunds"] - p["returned"], ZERO)


def available_for_payment(req, account_id) -> Decimal:
    """Доступно для оплаты из подотчёта по этой заявке: выданное по ней минус оплаченное и сданное.
    Деньги, возвращённые поставщиком, и деньги других заявок сюда не входят."""
    p = _parts(req.pk, account_id)
    own = p["received"] - p["paid"] - max(p["returned"] - p["refunds"], ZERO) - p["withheld"]
    return max(min(own, in_hand(req.pk, account_id)), ZERO)


def fund_outflow(req) -> Decimal:
    """Покинуло фонд валюты под отчёт по заявке и не вернулось в кассу (для расчёта резерва)."""
    sync_moves(req.pk)
    sent = _sum(AccountableIssue.unscoped.filter(request=req, status__in=IN_FLIGHT))
    back = _sum(AccountableReturn.unscoped.filter(request=req, status__in=DONE), "received_amount")
    return sent - back


def issue_cap(req) -> Decimal:
    """Сколько ещё можно выдать под отчёт: утверждено − прямые оплаты − уже выданное + сданное обратно."""
    sync_moves(req.pk)
    sent = _sum(AccountableIssue.unscoped.filter(request=req).exclude(status=MoveStatus.CANCELLED))
    back = _sum(AccountableReturn.unscoped.filter(request=req).exclude(status=MoveStatus.CANCELLED))
    return (req.approved_amount or ZERO) - request_selectors.direct_paid_net(req) - sent + back


def close_blockers(req) -> list[str]:
    sync_moves(req.pk)
    issues = AccountableIssue.unscoped.filter(request=req)
    returns = AccountableReturn.unscoped.filter(request=req)
    pending = (issues.filter(status__in=(MoveStatus.CREATED, MoveStatus.SENT, MoveStatus.DISCREPANCY)).exists()
               or returns.filter(status__in=(MoveStatus.SENT, MoveStatus.DISCREPANCY)).exists())
    accounts = set(issues.values_list("money_account_id", flat=True))
    if pending or any(in_hand(req.pk, a) != 0 for a in accounts):
        return ["unreturned_accountable_funds"]
    return []


def visible_issues():
    sync_moves()
    qs = AccountableIssue.objects.all()
    if current_role() == "CEO":
        return qs
    uid = current_user_id()
    return qs.filter(Q(employee_id=uid) | Q(issued_by_id=uid))


def visible_returns():
    sync_moves()
    qs = AccountableReturn.objects.all()
    if current_role() == "CEO":
        return qs
    uid = current_user_id()
    return qs.filter(Q(employee_id=uid) | Q(receiver_id=uid))


def can_see_employee(employee_id) -> bool:
    return current_role() == "CEO" or str(employee_id) == str(current_user_id())


def employee_card(employee_id) -> list[dict]:
    """Карточка сотрудника по валютам: получено, оплачено, возвращено поставщиком, сдано, остаток, к сдаче, сроки."""
    today = business_today()
    rows: dict = {}
    pairs = (AccountableIssue.objects.filter(employee_id=employee_id).exclude(status=MoveStatus.CANCELLED)
             .values_list("request_id", "money_account_id", "currency").distinct())
    for request_id, account_id, currency in pairs:
        p = _parts(request_id, account_id)
        row = rows.setdefault(currency, {"currency": currency, "received": ZERO, "paid": ZERO,
                                         "supplier_refunds": ZERO, "returned": ZERO, "balance": ZERO,
                                         "must_return_to_cash": ZERO, "overdue": ZERO})
        balance = p["received"] - p["paid"] + p["refunds"] - p["returned"] - p["withheld"]
        row["received"] += p["received"]
        row["paid"] += p["paid"]
        row["supplier_refunds"] += p["refunds"]
        row["returned"] += p["returned"]
        row["balance"] += balance
        row["must_return_to_cash"] += must_return(request_id, account_id)
        due = (AccountableIssue.objects.filter(request_id=request_id, money_account_id=account_id,
                                               status__in=DONE).order_by("report_due_on")
               .values_list("report_due_on", flat=True).first())
        if balance > 0 and due and due < today:
            row["overdue"] += balance
    return sorted(rows.values(), key=lambda r: r["currency"])


def balances() -> list[dict]:
    """CEO — все сотрудники; остальные — только свой подотчёт."""
    employees = AccountableIssue.objects.values_list("employee_id", flat=True).distinct()
    if current_role() != "CEO":
        employees = [current_user_id()]
    return [{"employee_id": str(e), "currencies": employee_card(e)} for e in employees]

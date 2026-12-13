"""Чтение казначейства с фильтрацией по роли. Скрытое неотличимо от несуществующего."""
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.context import current_role
from apps.ledger.models import EntryLine

from .exceptions import NotFound
from .models import (
    FUND_KINDS,
    AccountKind,
    CashReconciliation,
    FxExchange,
    MoneyAccount,
    MoneyAccountBalance,
    Reservation,
    Transfer,
)

CEO_DISPLAY = "Генеральный директор"
ZERO = Decimal("0.00")


def _is_ceo():
    return current_role() == "CEO"


def visible_accounts(company_id, user_id):
    qs = MoneyAccount.unscoped.filter(company_id=company_id).select_related("balance_row")
    if _is_ceo():
        return qs.order_by("kind", "currency", "name")
    # Не-CEO: только свои неконфиденциальные счета; транзитный счёт — системный.
    return qs.filter(responsible_user_id=user_id, is_confidential=False).exclude(
        kind=AccountKind.TRANSIT).order_by("kind", "currency", "name")


def get_account(company_id, user_id, account_id) -> MoneyAccount:
    acc = visible_accounts(company_id, user_id).filter(pk=account_id).first()
    if acc is None:
        raise NotFound("Счёт не найден")
    return acc


def shows_balance(account) -> bool:
    """Бухгалтер видит назначенный банковский счёт без остатка (API §7.1)."""
    return _is_ceo() or account.kind != AccountKind.BANK


def account_operations(company_id, user_id, account_id):
    acc = get_account(company_id, user_id, account_id)
    if not shows_balance(acc):
        raise NotFound("Счёт не найден")
    qs = EntryLine.unscoped.filter(company_id=company_id, money_account_id=acc.pk, account_code=acc.ledger_code)
    if not _is_ceo():
        qs = qs.filter(is_confidential=False)
    return qs.select_related("entry").order_by("-entry_date", "-entry__number")


def visible_transfers(company_id, user_id):
    # Без соединения со счетами: скрытый RLS счёт-отправитель не должен «съедать» строку передачи у получателя.
    qs = Transfer.unscoped.filter(company_id=company_id)
    if _is_ceo():
        return qs.order_by("-created_at")
    return qs.filter(Q(sender_id=user_id) | Q(receiver_id=user_id) | Q(created_by_id=user_id),
                     is_confidential=False).order_by("-created_at")


def get_transfer(company_id, user_id, transfer_id) -> Transfer:
    t = visible_transfers(company_id, user_id).filter(pk=transfer_id).first()
    if t is None:
        raise NotFound("Передача не найдена")
    return t


def transfer_party(transfer: Transfer, side: str) -> dict:
    """Сторона передачи для ответа API. Конфиденциальный счёт для не-CEO — только «Генеральный директор»,
    без id и вида счёта (нельзя отличить домашнюю кассу от 1005)."""
    confidential = transfer.from_confidential if side == "from" else transfer.to_confidential
    account_id = transfer.source_account_id if side == "from" else transfer.target_account_id
    if confidential and not _is_ceo():
        return {"display": CEO_DISPLAY}
    if account_id is None:
        return {"display": CEO_DISPLAY}
    acc = MoneyAccount.unscoped.filter(pk=account_id).first()
    if acc is None:  # счёт скрыт на уровне БД
        return {"display": CEO_DISPLAY}
    return {"id": str(acc.pk), "display": acc.name, "kind": acc.kind}


def visible_reconciliations(company_id, user_id, money_account_id=None):
    qs = CashReconciliation.unscoped.filter(company_id=company_id)
    if not _is_ceo():
        qs = qs.filter(money_account__responsible_user_id=user_id, is_confidential=False)
    if money_account_id:
        qs = qs.filter(money_account_id=money_account_id)
    return qs.order_by("-day")


def visible_exchanges(company_id, user_id):
    qs = FxExchange.unscoped.filter(company_id=company_id)
    if not _is_ceo():
        qs = qs.filter(responsible_id=user_id, is_confidential=False)
    return qs.order_by("-created_at")


def transfer_state(company_id, transfer_id):
    """Состояние передачи без счетов и участников (apps.treasury.hooks.TransferInfo) или None.

    Не зависит от роли: предназначено модулям-владельцам заявок и подотчёта, которые сами отвечают за то,
    кому показать связанную с передачей запись. Конфиденциальных счетов не раскрывает.
    """
    from .hooks import transfer_info

    t = Transfer.unscoped.filter(company_id=company_id, pk=transfer_id).first()
    return transfer_info(t) if t else None


def transfer_states(company_id, transfer_ids) -> dict:
    from .hooks import transfer_info

    return {t.pk: transfer_info(t) for t in Transfer.unscoped.filter(company_id=company_id, pk__in=list(transfer_ids))}


def treasury_summary(company_id) -> list[dict]:
    """Сводка по валютам — только CEO (проверяет вызывающий view и сервис free_funds)."""
    if not _is_ceo():
        raise NotFound("Не найдено")
    rows = (MoneyAccountBalance.unscoped.filter(company_id=company_id)
            .values("money_account__currency", "money_account__kind").annotate(s=Sum("balance")))
    out: dict = {}
    for r in rows:
        cur = out.setdefault(r["money_account__currency"], {"currency": r["money_account__currency"], "by_kind": {}})
        cur["by_kind"][r["money_account__kind"]] = r["s"]
    res = (Reservation.unscoped.filter(company_id=company_id, status="ACTIVE")
           .values("currency", "funding_mode").annotate(s=Sum("amount")))
    reserved = {(r["currency"], r["funding_mode"]): r["s"] for r in res}
    for cur, data in out.items():
        kinds = data["by_kind"]
        total = sum((kinds.get(k, ZERO) for k in FUND_KINDS), ZERO)
        funded = reserved.get((cur, "FUNDED"), ZERO)
        transit = kinds.get("TRANSIT", ZERO)
        # Решение «считать ли деньги в пути частью общего остатка» — за директором (вопрос в OPEN_QUESTIONS):
        # отдаём все три величины; balance_total сохранён для совместимости и равен balance_on_accounts.
        data.update(balance_total=total, balance_on_accounts=total, balance_with_transit=total + transit,
                    in_transit=transit,
                    accountable=kinds.get("ACCOUNTABLE", ZERO), reserved_funded=funded,
                    reserved_future_funding=reserved.get((cur, "FUTURE_FUNDING"), ZERO), free=total - funded)
    return sorted(out.values(), key=lambda d: d["currency"])


def active_reservation_amounts(company_id, payment_request_ids) -> dict:
    """Активные резервы по заявкам (только чтение, для карточки проекта): {payment_request_id: amount}
    в валюте резерва (= валюте заявки). Доступ проверяет вызывающий (карточка проекта — только CEO)."""
    if not payment_request_ids:
        return {}
    rows = (Reservation.unscoped.filter(company_id=company_id, status="ACTIVE",
                                        payment_request_id__in=list(payment_request_ids))
            .values("payment_request_id").annotate(s=Sum("amount")))
    return {r["payment_request_id"]: r["s"] for r in rows}

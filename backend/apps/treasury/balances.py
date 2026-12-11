"""Блокировка денежных счетов и кэш остатков. Вызывается из ledger.post_entry через хуки."""
from decimal import ROUND_HALF_UP, Decimal

from django.db import OperationalError, connection, transaction

from apps.ledger.exceptions import InsufficientFunds, InvalidLine, LedgerError
from apps.ledger.models import Side

from .models import MoneyAccount, MoneyAccountBalance

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
LOCK_TIMEOUT = "5s"


def lock_accounts(company_id, account_ids) -> dict:
    """SELECT … FOR UPDATE по возрастанию id (канон §1.5). Повторный вызов в той же транзакции безопасен.

    Все счета одной команды блокируются одним вызовом. Невидимый (чужой, скрытый RLS) счёт = не существует.
    """
    ids = sorted({i for i in account_ids if i})
    if not ids:
        return {}
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            accounts = {
                a.pk: a
                for a in MoneyAccount.unscoped.select_for_update().filter(company_id=company_id, pk__in=ids)
                .order_by("pk")
            }
    except OperationalError as exc:
        raise LedgerError("Счёт занят другой операцией, повторите попытку") from exc
    if len(accounts) != len(ids):
        raise InvalidLine("Денежный счёт не найден")
    return accounts


def apply_money_lines(company_id, lines, entry, allow_negative_balance):
    """Обновляет кэш остатков по денежным строкам проводки. Счета уже заблокированы lock_accounts."""
    deltas: dict = {}
    for ln in lines:
        if not ln.money_account_id:
            continue
        sign = 1 if ln.side == Side.DEBIT else -1
        d = deltas.setdefault(ln.money_account_id, [ZERO, ZERO])
        d[0] += sign * ln.amount
        d[1] += sign * ln.amount_base
    if not deltas:
        return
    accounts = lock_accounts(company_id, deltas.keys())
    for acc_id in deltas:
        acc = accounts[acc_id]
        for line in (x for x in lines if x.money_account_id == acc_id):
            if line.account_code != acc.ledger_code or line.currency != acc.currency:
                raise InvalidLine("Счёт плана или валюта строки не соответствуют денежному счёту")
        if not acc.is_active:
            raise InvalidLine("Денежный счёт деактивирован")
    rows = {
        b.money_account_id: b
        for b in MoneyAccountBalance.unscoped.select_for_update().filter(company_id=company_id,
                                                                         money_account_id__in=list(deltas))
        .order_by("money_account_id")
    }
    for acc_id, (amount, base) in deltas.items():
        row = rows.get(acc_id)
        if row is None:  # pragma: no cover — строка создаётся вместе со счётом
            raise InvalidLine("Не найден остаток денежного счёта")
        new_balance = row.balance + amount
        if new_balance < 0:
            # Денежный остаток не бывает отрицательным даже по корректировке (CHECK в БД); недостача оформляется
            # проводкой CASH_SHORTAGE. Сумма остатка в сообщение не попадает: ошибка не раскрывает остаток.
            raise InsufficientFunds("Недостаточно средств на счёте")
        row.balance = new_balance
        row.balance_base = row.balance_base + base
        row.updated_entry = entry
        row.save(update_fields=["balance", "balance_base", "updated_entry"])


def carrying_base(account: MoneyAccount, balance_row: MoneyAccountBalance, amount: Decimal) -> Decimal:
    """Балансовая стоимость выбывающей суммы в TJS (средняя по счёту). Для TJS — сама сумма."""
    if account.currency == "TJS":
        return amount
    if balance_row.balance <= 0 or amount > balance_row.balance:
        raise InsufficientFunds("Недостаточно средств на счёте")
    if amount == balance_row.balance:
        return balance_row.balance_base
    return (balance_row.balance_base * amount / balance_row.balance).quantize(CENT, rounding=ROUND_HALF_UP)

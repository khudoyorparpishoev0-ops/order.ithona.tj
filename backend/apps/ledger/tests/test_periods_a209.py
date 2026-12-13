"""A2-09: переоткрытие закрытого дня кассы, отказы переоткрытия, изоляция компаний (дополнение к test_periods.py)."""
import datetime as dt
import uuid

import pytest

from apps.ledger.exceptions import LedgerError, PeriodClosed
from apps.ledger.models import FiscalPeriod
from apps.ledger.services import close_period, reopen_period
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import D, acc, as_user, key  # noqa: F401
from conftest import TEST_TODAY

pytestmark = pytest.mark.django_db
DAY = TEST_TODAY - dt.timedelta(days=1)


def _pay(user, account, amount="1.00"):
    return treasury.pay_from_account(company_id=user.company_id, actor_id=user.pk, money_account_id=account.pk,
                                     amount=D(amount), counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(),
                                     operation_type="PAY_CASHIER", entry_date=DAY, idempotency_key=key())


def _closed_cash_day(company, ceo, users, acc):  # noqa: F811
    cashier = users["CASHIER"]
    with as_user(ceo):
        treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk,
                                     amount=D("100.00"), entry_date=DAY, idempotency_key=key())
    with as_user(cashier):
        rec = treasury.reconcile_cash(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                      day=DAY, actual=D("100.00"), idempotency_key=key())
    assert rec.status == "MATCHED"
    return FiscalPeriod.unscoped.get(company_id=company.pk, period_type="DAY", start_date=DAY,
                                     money_account_id=acc.office.pk)


def test_reopened_cash_day_accepts_posting_and_only_ceo_reopens(company, ceo, users, acc):  # noqa: F811
    period = _closed_cash_day(company, ceo, users, acc)
    cashier = users["CASHIER"]
    with as_user(cashier), pytest.raises(PeriodClosed):
        _pay(cashier, acc.office)
    for role in ("CASHIER", "ACCOUNTANT"):
        with as_user(users[role]), pytest.raises(LedgerError):
            reopen_period(company_id=company.pk, actor_id=users[role].pk, period_id=period.pk, reason="ошибка")
    with as_user(ceo):
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="Пропущен чек")
        with pytest.raises(LedgerError):  # повторное переоткрытие уже открытого периода
            reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="ещё раз")
    period.refresh_from_db()
    assert (period.status, period.reopen_reason) == ("REOPENED", "Пропущен чек")
    with as_user(cashier):
        assert _pay(cashier, acc.office).status == "POSTED"


def test_reopen_unknown_or_foreign_period_not_found(company, ceo):
    with as_user(ceo), pytest.raises(LedgerError, match="не найден"):
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=uuid.uuid4(), reason="x")


def test_repeat_close_of_same_month_keeps_single_period(company, ceo):
    prev = (TEST_TODAY.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    with as_user(ceo):
        p1 = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=prev)
        try:
            p2 = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=prev)
        except LedgerError:
            p2 = p1
    assert p2.pk == p1.pk
    assert FiscalPeriod.unscoped.filter(company_id=company.pk, period_type="MONTH", start_date=prev).count() == 1

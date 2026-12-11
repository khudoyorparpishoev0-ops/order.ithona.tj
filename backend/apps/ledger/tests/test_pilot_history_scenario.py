"""Сквозной сценарий решения №4 (канон §9.3): пилот на временных остатках → операции 2027 → закрытый январь 2027 →
загрузка истории и замена источника остатков → закрытие 2026 года. Остатки и операции 2027 не меняются,
двойного учёта нет. Время в тесте сдвигается подменой timezone.now. Данные вымышленные."""
import datetime as dt
import uuid

import pytest
from django.utils import timezone

from apps.ledger import selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, close_period, opening_source_state, post_opening_provisional
from apps.ledger.tests.helpers import D, post, uid
from apps.ledger.tests.test_opening import SUPPLIER, backup_store, history, switch  # noqa: F401
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import acc, as_user, bal, fund, key  # noqa: F401

pytestmark = pytest.mark.django_db
BS_PREFIXES = ("1", "2")  # активы и обязательства


def at(monkeypatch, year, month, day):
    fixed = dt.datetime(year, month, day, 7, 0, tzinfo=dt.UTC)  # 12:00 по Душанбе
    monkeypatch.setattr(timezone, "now", lambda: fixed)


def balance_sheet(company, on_date):
    return {r["code"]: r["balance"] for r in selectors.trial_balance(company.pk, on_date)
            if r["code"][0] in BS_PREFIXES and r["balance"]}


def reconcile(user, account, day, actual):
    with as_user(user):
        return treasury.reconcile_cash(company_id=user.company_id, actor_id=user.pk, money_account_id=account.pk,
                                       day=day, actual=D(actual), idempotency_key=key())


def close(ceo, start, period_type="MONTH"):
    with as_user(ceo):
        return close_period(company_id=ceo.company_id, actor_id=ceo.pk, period_type=period_type, start_date=start)


def test_pilot_then_history_switch_then_year_close_keeps_2027(company, ceo, users, acc, monkeypatch):  # noqa: F811
    cashier = users["CASHIER"]
    # --- 31.12.2026: сверенные временные остатки (касса 1000, долг поставщику 150), день кассы закрыт сверкой
    at(monkeypatch, 2026, 12, 31)
    fund(ceo, acc.office, "1000.00")
    with as_user(ceo):
        post_opening_provisional(
            company_id=company.pk, actor_id=ceo.pk, entry_date=dt.date(2026, 12, 31), idempotency_key=key(),
            scope_id=SUPPLIER, lines=[Line("3090", "DEBIT", D("150.00")),
                                      Line("2010", "CREDIT", D("150.00"), counterparty_id=SUPPLIER)])
    assert reconcile(cashier, acc.office, dt.date(2026, 12, 31), "1000.00").status == "MATCHED"

    # --- январь 2027: операции пилота, сверка, закрытие месяца
    at(monkeypatch, 2027, 1, 15)
    category = uid()
    with as_user(ceo):
        paid = treasury.pay_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk, amount=D("100.00"),
            counterparty_id=SUPPLIER, payment_request_id=uuid.uuid4(), operation_type="PAY_CASHIER",
            entry_date=dt.date(2027, 1, 15), idempotency_key=key())
        expense = post(company, ceo, entry_date=dt.date(2027, 1, 20), lines=[
            Line("6010", "DEBIT", D("40.00"), expense_category_id=category),
            Line("2010", "CREDIT", D("40.00"), counterparty_id=SUPPLIER)])
    reconcile(cashier, acc.office, dt.date(2027, 1, 15), "900.00")
    at(monkeypatch, 2027, 2, 5)
    assert close(ceo, dt.date(2027, 1, 1)).status == "CLOSED"

    # --- март 2027: история загружена; снимок до замены
    at(monkeypatch, 2027, 3, 10)
    dates = [dt.date(2026, 12, 31), dt.date(2027, 1, 1), dt.date(2027, 1, 31), dt.date(2027, 3, 10)]
    with as_user(ceo):
        before = {d: balance_sheet(company, d) for d in dates}
        result_2027_before = selectors.account_balance(company.pk, "6010", expense_category_id=category).amount_base
    ids_2027 = set(JournalEntry.unscoped.filter(company=company, fiscal_year=2027).values_list("pk", flat=True))
    lines_2027 = EntryLine.unscoped.filter(company=company, entry__fiscal_year=2027).count()
    assert before[dt.date(2026, 12, 31)] == before[dt.date(2027, 1, 1)]  # журнал сквозной

    source = switch(ceo, company, history(acc.office))  # закрытый день 31.12.2026 и закрытый январь не мешают
    assert source.mode == "HISTORICAL"

    # --- закрытие 2026 года после замены
    for m in range(1, 13):
        close(ceo, dt.date(2026, m, 1))
    assert close(ceo, dt.date(2026, 1, 1), "YEAR").status == "CLOSED"

    with as_user(ceo):
        after = {d: balance_sheet(company, d) for d in dates}
        end_2026 = {r["code"]: r["balance"] for r in selectors.trial_balance(company.pk, dt.date(2026, 12, 31))}
        tb = selectors.trial_balance(company.pk)
        assert selectors.account_balance(company.pk, "6010", expense_category_id=category).amount_base == \
            result_2027_before
    assert after == before  # остатки активов и обязательств на каждую дату 2027 не изменились
    assert bal(acc.office) == D("900.00")
    # операции 2027 сохранены: те же проводки, тот же статус, новых строк в 2027 году не появилось
    assert set(JournalEntry.unscoped.filter(company=company, fiscal_year=2027).values_list("pk", flat=True)) == ids_2027
    assert EntryLine.unscoped.filter(company=company, entry__fiscal_year=2027).count() == lines_2027
    paid.refresh_from_db()
    expense.refresh_from_db()
    assert (paid.status, expense.status) == ("POSTED", "POSTED")
    # двойного учёта нет: временных остатков не осталось, 3090 и счета результата 2026 свёрнуты на 3020
    state = opening_source_state(company.pk)
    assert (state["mode"], state["provisional_entries"], state["invariant_ok"]) == ("HISTORICAL", 0, True)
    assert (end_2026.get("3090", D("0.00")), end_2026.get("4020", D("0.00")), end_2026.get("6010", D("0.00"))) == (
        D("0.00"), D("0.00"), D("0.00"))
    assert end_2026["3020"] == D("850.00")  # 800 ввод остатков + 200 доход − 150 расход 2026 года
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)
    assert not JournalEntry.unscoped.filter(company=company, fiscal_year=2027, is_historical=True).exists()

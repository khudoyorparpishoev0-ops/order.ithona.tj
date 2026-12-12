"""AGENT-02: адресная проверка инвариантов главной книги (команда директора 12–13.12, раздел 5).

Свойства (hypothesis): несбалансированная проводка всегда отклоняется и ничего не пишет; float отклоняется;
повтор с тем же ключом идемпотентен, тот же ключ с другим телом — конфликт; закрытый период не принимает
проводку ни при каком содержимом; проведённые строки нельзя изменить или удалить даже владельцем БД.
"""
import datetime as dt
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.core.context import company_context
from apps.ledger.exceptions import IdempotencyConflict, InvalidLine, PeriodClosed, UnbalancedEntry
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, business_today, close_period, money
from conftest import make_company, make_user

from .helpers import post, uid

pytestmark = pytest.mark.django_db
SETTINGS = settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
amounts = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("9999999.99"), places=2)


def _world():
    company = make_company(f"ООО «Инвариант {uid()}»")
    ceo = make_user(company, "CEO", email=f"ceo-{uid()}@example.test")
    return company, ceo


def _lines(debit, credit):
    return [Line("6010", "DEBIT", debit, expense_category_id=uid()),
            Line("2010", "CREDIT", credit, counterparty_id=uid())]


@SETTINGS
@given(debit=amounts, delta=st.decimals(min_value=Decimal("0.01"), max_value=Decimal("1000"), places=2),
       sign=st.sampled_from([1, -1]))
def test_unbalanced_entry_is_always_rejected_and_writes_nothing(db, debit, delta, sign):
    credit = debit + sign * delta
    if credit <= 0:
        credit = debit + delta
    company, ceo = _world()
    with company_context(company.pk, ceo.pk, "CEO"):
        with pytest.raises(UnbalancedEntry):
            post(company, ceo, _lines(debit, credit))
        assert not JournalEntry.unscoped.filter(company=company).exists()
        assert not EntryLine.unscoped.filter(company=company).exists()


@pytest.mark.parametrize("value", [0.1, 100.0, 1e-2])
def test_float_is_rejected_everywhere_money_is_parsed(value):
    with pytest.raises(InvalidLine):
        money(value)


@SETTINGS
@given(amount=amounts, other=amounts)
def test_replay_is_idempotent_and_key_reuse_with_other_body_conflicts(db, amount, other):
    company, ceo = _world()
    lines = _lines(amount, amount)
    with company_context(company.pk, ceo.pk, "CEO"):
        first = post(company, ceo, lines, key="same-key")
        again = post(company, ceo, lines, key="same-key")
        assert first.pk == again.pk
        if other != amount:
            with pytest.raises(IdempotencyConflict):
                post(company, ceo, _lines(other, other), key="same-key")
        assert JournalEntry.unscoped.filter(company=company).count() == 1


@SETTINGS
@given(amount=amounts, day=st.integers(min_value=1, max_value=28))
def test_closed_month_accepts_no_entry(db, amount, day):
    company, ceo = _world()
    month = (business_today().replace(day=1) - dt.timedelta(days=1)).replace(day=1)  # прошлый месяц
    with company_context(company.pk, ceo.pk, "CEO"):
        close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=month)
        with pytest.raises(PeriodClosed):
            post(company, ceo, _lines(amount, amount), entry_date=month.replace(day=day))
        assert not JournalEntry.unscoped.filter(company=company).exists()


@pytest.mark.parametrize("sql", [
    "UPDATE ledger_entry_line SET amount = amount + 1 WHERE entry_id = %s",
    "DELETE FROM ledger_entry_line WHERE entry_id = %s",
    "UPDATE ledger_journal_entry SET description = 'подмена' WHERE id = %s",
    "DELETE FROM ledger_journal_entry WHERE id = %s",
])
def test_posted_entry_is_immutable_even_for_db_owner(sql):
    company, ceo = _world()
    with company_context(company.pk, ceo.pk, "CEO"):
        entry = post(company, ceo, _lines(Decimal("10.00"), Decimal("10.00")))
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute(sql, [entry.pk])

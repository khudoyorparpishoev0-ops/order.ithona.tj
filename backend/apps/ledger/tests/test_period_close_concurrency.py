"""A2-09: закрытие периода и одновременное проведение (блокировка периодов компании).

Без блокировки проводка, прошедшая проверку «период открыт», могла зафиксироваться уже после закрытия месяца,
а закрытие — завершиться, не дождавшись её. Оба теста роли приложения (RLS) и отдельные соединения."""
import datetime as dt
import threading
import time
import uuid

import pytest
from django.db import transaction

from apps.core.rls import rls_context
from apps.ledger.exceptions import PeriodClosed
from apps.ledger.models import FiscalPeriod, JournalEntry
from apps.ledger.services import close_period
from apps.ledger.tests.helpers import post
from apps.treasury.tests.test_concurrency import run_parallel
from conftest import TEST_TODAY

pytestmark = [pytest.mark.django_db(transaction=True, serialized_rollback=True), pytest.mark.concurrency]

MONTH = TEST_TODAY.replace(day=1)
PREV = (MONTH - dt.timedelta(days=1)).replace(day=1)
IN_PREV = PREV.replace(day=10)
HOLD = 1.5  # сек: столько открытая транзакция удерживает блокировку


def _ctx(user):
    return rls_context(user.company_id, user.pk, "CEO")


def test_close_waits_for_in_flight_posting_into_the_month(company, ceo):
    posted, marks = threading.Event(), {}

    def posting():
        with _ctx(ceo), transaction.atomic():
            post(company, ceo, entry_date=IN_PREV, key=f"k-{uuid.uuid4()}")
            posted.set()
            time.sleep(HOLD)
            marks["before_commit"] = time.monotonic()
        return "posted"

    def closing():
        assert posted.wait(10)
        with _ctx(ceo):
            close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=PREV)
        marks["closed"] = time.monotonic()
        return "closed"

    results = run_parallel([posting, closing])
    assert results == ["posted", "closed"], results
    # Закрытие не завершилось, пока проводка в этот месяц не была зафиксирована
    assert marks["closed"] > marks["before_commit"], marks
    assert JournalEntry.unscoped.filter(company=company, entry_date=IN_PREV).count() == 1


def test_posting_started_during_close_is_rejected_after_close_commits(company, ceo):
    closing_started = threading.Event()

    def closing():
        with _ctx(ceo), transaction.atomic():
            close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=PREV)
            closing_started.set()
            time.sleep(HOLD)
        return "closed"

    def posting():
        assert closing_started.wait(10)
        with _ctx(ceo):
            return post(company, ceo, entry_date=IN_PREV, key=f"k-{uuid.uuid4()}")

    results = run_parallel([closing, posting])
    assert results[0] == "closed", results
    assert isinstance(results[1], PeriodClosed), results
    assert not JournalEntry.unscoped.filter(company=company, entry_date=IN_PREV).exists()
    assert FiscalPeriod.unscoped.get(company=company, period_type="MONTH", start_date=PREV).status == "CLOSED"

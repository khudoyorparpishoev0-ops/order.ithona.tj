"""A2-09 (T2): закрытие месяца — резервы показываются и не блокируют; цикл закрыть/переоткрыть/закрыть оставляет
полную историю в журнале аудита; проводка с fact_date в закрытом месяце идёт датой открытого периода (№37);
правило момента закрытия месяца (D-41, вопрос директора) не меняется — фиксируется текущее поведение."""
import datetime as dt
import uuid

import pytest

from apps.audit.models import AuditEvent
from apps.ledger.exceptions import LedgerError, PeriodClosed
from apps.ledger.models import FiscalPeriod
from apps.ledger.selectors import posting_date_for
from apps.ledger.services import close_check, close_period, reopen_period
from apps.ledger.tests.helpers import post
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import as_user
from conftest import TEST_TODAY

pytestmark = pytest.mark.django_db

MONTH = TEST_TODAY.replace(day=1)
PREV = (MONTH - dt.timedelta(days=1)).replace(day=1)
PREV_END = MONTH - dt.timedelta(days=1)


def _close(ceo, start=PREV):
    return close_period(company_id=ceo.company_id, actor_id=ceo.pk, period_type="MONTH", start_date=start)


def test_active_reservation_is_shown_and_does_not_block_close(company, ceo):
    req_id = uuid.uuid4()
    with as_user(ceo):
        treasury.create_reservation(company_id=company.pk, actor_id=ceo.pk, payment_request_id=req_id,
                                    currency="TJS", amount="50.00", funding_mode="FUTURE_FUNDING")
        found = {i.code: i for i in close_check(company_id=company.pk, period_type="MONTH", start_date=PREV)}
        assert found["active_reservations"].blocking is False
        issue = found["active_reservations"]
        assert issue.count == 1 and str(req_id) in issue.as_dict()["items"]
        period = _close(ceo)
    assert period.status == "CLOSED"
    ev = AuditEvent.objects.filter(company=company, action="ledger.period_closed", object_id=str(period.pk)).get()
    assert "active_reservations" in {c["code"] for c in ev.data["carried"]}  # перенесено явно, не скрыто


def test_close_reopen_close_keeps_full_history_and_requires_reason(company, ceo):
    with as_user(ceo):
        p = _close(ceo)
        with pytest.raises(LedgerError, match="причина"):
            reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=p.pk, reason="  ")
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=p.pk, reason="Первая причина")
        _close(ceo)
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=p.pk, reason="Вторая причина")
        _close(ceo)
    actions = list(AuditEvent.objects.filter(company=company, object_id=str(p.pk)).order_by("seq")
                   .values_list("action", "data"))
    assert [a for a, _ in actions] == ["ledger.period_closed", "ledger.period_reopened", "ledger.period_closed",
                                       "ledger.period_reopened", "ledger.period_closed"]
    assert [d["reason"] for a, d in actions if a == "ledger.period_reopened"] == ["Первая причина", "Вторая причина"]
    assert FiscalPeriod.unscoped.filter(company=company, period_type="MONTH", start_date=PREV).count() == 1


def test_posting_into_closed_month_rejected_and_rule_37_moves_to_open_date(company, ceo):
    fact = PREV.replace(day=15)
    with as_user(ceo):
        _close(ceo)
        with pytest.raises(PeriodClosed):
            post(company, ceo, entry_date=fact)
        target = posting_date_for(company.pk, fact)
        assert target == TEST_TODAY  # закрытый период → текущая дата
        e = post(company, ceo, entry_date=target, fact_date=fact)
    assert (e.entry_date, e.fact_date) == (TEST_TODAY, fact)


def test_d41_current_rule_month_closable_on_its_last_day_not_before(company, ceo, business_clock):
    """D-41 (вопрос директора, правило не менять): сейчас месяц можно закрыть уже в его последний день
    (`end_date > business_today` блокирует только раньше). Тест фиксирует нынешнее поведение."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Dushanbe")
    business_clock.set(dt.datetime.combine(PREV_END - dt.timedelta(days=1), dt.time(12), tz))
    with as_user(ceo), pytest.raises(LedgerError, match="ещё не завершился"):
        _close(ceo)
    business_clock.set(dt.datetime.combine(PREV_END, dt.time(12), tz))
    with as_user(ceo):
        assert _close(ceo).status == "CLOSED"

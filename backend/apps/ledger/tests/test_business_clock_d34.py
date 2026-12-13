"""D-34: бизнес-дата и полночь по Asia/Dushanbe (UTC+5) на управляемых часах теста.

23:59:59 Душанбе = 18:59:59 UTC, 00:00:01 Душанбе = 19:00:01 UTC. Проверяется, что дата меняется ровно на
границе, что продукт (проводки, закрытие периода) и тест видят одну и ту же дату, и что прогон, реальное
время которого пересекает полночь, не меняет бизнес-дату прогона (причина ложных падений D-34).
"""
import datetime as dt

import pytest

from apps.core.context import company_context
from apps.core.timeutils import business_now, business_today
from apps.ledger.exceptions import LedgerError
from apps.ledger.services import business_today as ledger_business_today
from apps.ledger.services import close_period
from conftest import BUSINESS_CLOCK, TEST_TODAY, make_company, make_user

from .helpers import uid

UTC = dt.UTC
BEFORE = dt.datetime(2026, 11, 30, 18, 59, 59, tzinfo=UTC)   # 30.11.2026 23:59:59 Душанбе
AFTER = dt.datetime(2026, 11, 30, 19, 0, 1, tzinfo=UTC)      # 01.12.2026 00:00:01 Душанбе


def test_business_date_switches_exactly_at_dushanbe_midnight(business_clock):
    business_clock.set(BEFORE)
    assert business_today() == ledger_business_today() == dt.date(2026, 11, 30)
    assert business_now().hour == 23
    business_clock.set(AFTER)
    assert business_today() == ledger_business_today() == dt.date(2026, 12, 1)
    business_clock.set(dt.datetime(2026, 11, 30, 19, 0, 0, tzinfo=UTC))
    assert business_today() == dt.date(2026, 12, 1)


def test_clock_is_restored_after_test_and_run_date_is_stable():
    # Предыдущий тест заморозил часы; фикстура вернула общие часы прогона.
    assert BUSINESS_CLOCK.frozen is None
    assert business_today() == TEST_TODAY


@pytest.mark.django_db
def test_month_close_guard_flips_at_midnight(business_clock):
    """Правило закрытия: месяц нельзя закрыть, пока его последний день (30.11) позже «сегодня».
    Граница правила — полночь 29.11 → 30.11 по Душанбе (действующее правило не менялось)."""
    company = make_company(f"ООО «Полночь {uid()}»")
    ceo = make_user(company, "CEO", email=f"ceo-{uid()}@example.test")
    with company_context(company.pk, ceo.pk, "CEO"):
        business_clock.set(dt.datetime(2026, 11, 29, 18, 59, 59, tzinfo=UTC))  # 29.11 23:59:59 Душанбе
        with pytest.raises(LedgerError, match="ещё не завершился"):
            close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH",
                         start_date=dt.date(2026, 11, 1))
        business_clock.set(dt.datetime(2026, 11, 29, 19, 0, 1, tzinfo=UTC))    # 30.11 00:00:01 Душанбе
        period = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH",
                              start_date=dt.date(2026, 11, 1))
        assert period.status == "CLOSED"


@pytest.mark.parametrize("start_local_hour", [13, 15, 20, 23])
def test_run_crossing_real_midnight_keeps_business_date(start_local_hour):
    """Регрессия D-34: прогон начался вечером, его реальное время перешло через полночь Душанбе.

    Часы прогона строятся так же, как в conftest (старт → 12:00 по Душанбе, сдвиг ≤ 0), но от
    имитируемого старта. Данные, созданные до полуночи, и проверка после неё видят одну бизнес-дату — как
    константы TODAY в модулях тестов. Без управляемых часов (старое поведение) дата бы сменилась.
    """
    from apps.core.timeutils import BUSINESS_TZ
    from conftest import BusinessClock

    start = dt.datetime(2026, 11, 30, start_local_hour, 0, 0, tzinfo=BUSINESS_TZ)
    noon = start.replace(hour=12)
    clock = BusinessClock(noon - start)
    real = {"now": start}
    clock.real_now = lambda: real["now"]
    created = clock.today()
    real["now"] = dt.datetime(2026, 12, 1, 0, 0, 1, tzinfo=BUSINESS_TZ)  # реальное время после полуночи
    assert real["now"].date() != start.date()          # старое поведение: дата сменилась бы
    assert clock.today() == created                     # управляемые часы: та же бизнес-дата
    assert clock.now().astimezone(BUSINESS_TZ).date() == created

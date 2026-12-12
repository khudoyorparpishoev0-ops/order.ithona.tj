import datetime as dt
import uuid
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.core.context import company_context
from apps.core.ids import uuid7
from apps.core.models import CompanySettings, Currency, FxRate, Sequence
from apps.core.numbering import next_number
from apps.core.rls import rls_context
from apps.core.timeutils import business_date, day_bounds_utc
from conftest import as_owner

pytestmark = pytest.mark.django_db


def _rate(company, value="10.90000000"):
    return FxRate.unscoped.create(
        company=company, currency_id="USD", rate=Decimal(value), rate_date=dt.date(2027, 1, 5), source="MANUAL"
    )


def test_uuid7_version_and_time_order():
    a, b = uuid7(), uuid7()
    assert a.version == 7 and b.version == 7 and a != b
    assert a.bytes[:6] <= b.bytes[:6]
    assert isinstance(a, uuid.UUID)


def test_currencies_seeded():
    assert set(Currency.objects.filter(is_active=True).values_list("code", flat=True)) == {"TJS", "USD"}


def test_settings_default_self_close_limit_is_zero(company):
    assert CompanySettings.unscoped.get(company=company).accountant_self_close_limit == Decimal("0.00")


def test_scoped_manager_is_closed_without_context(company, other_company):
    _rate(company)
    with as_owner():
        _rate(other_company)
    assert FxRate.objects.count() == 0
    with company_context(company.pk):
        assert FxRate.objects.count() == 1
        assert FxRate.objects.get().company_id == company.pk


def test_save_fills_company_from_context_and_rejects_foreign(company, other_company):
    with company_context(company.pk):
        seq = Sequence(key="x")
        seq.save()
        assert seq.company_id == company.pk
        with pytest.raises(ValidationError):
            Sequence(company=other_company, key="y").save()
    with pytest.raises(ValidationError):
        Sequence(key="z").save()


def test_money_is_decimal_not_float(company):
    _rate(company, "10.12345678")
    rate = FxRate.unscoped.get(company=company)
    assert isinstance(rate.rate, Decimal) and rate.rate == Decimal("10.12345678")


def test_next_number_is_sequential_per_company_key_year(company, other_company):
    with company_context(company.pk):
        assert [next_number("request", 2027) for _ in range(3)] == [1, 2, 3]
        assert next_number("request", 2028) == 1
        assert next_number("transfer", 2027) == 1
    with company_context(other_company.pk):
        assert next_number("request", 2027) == 1


def test_business_day_is_cut_in_dushanbe():
    late_utc = dt.datetime(2027, 1, 1, 20, 30, tzinfo=dt.UTC)  # 01:30 следующего дня в Душанбе (UTC+5)
    assert business_date(late_utc) == dt.date(2027, 1, 2)
    start, end = day_bounds_utc(dt.date(2027, 1, 2))
    assert start == dt.datetime(2027, 1, 1, 19, 0, tzinfo=dt.UTC) and end - start == dt.timedelta(days=1)


@pytest.mark.db_owner("сравнивает вид владельца и роли приложения")
def test_rls_hides_other_company_rows_under_app_role(company, other_company):
    _rate(company)
    _rate(other_company)
    assert FxRate.unscoped.count() == 2  # владелец-суперпользователь видит всё
    with rls_context(company.pk, role="CEO"):
        with connection.cursor() as cur:
            cur.execute("SELECT current_user, current_setting('app.company_id', true)")
            db_user, ctx_company = cur.fetchone()
        assert db_user == "fin_app" and ctx_company == str(company.pk)
        # unscoped: фильтра приложения нет, строки отсекает только RLS
        assert list(FxRate.unscoped.values_list("company_id", flat=True)) == [company.pk]
    with connection.cursor() as cur:
        cur.execute("SELECT current_user")
        assert cur.fetchone()[0] != "fin_app"  # контекст восстановлен


def test_rls_without_company_context_sees_nothing(company):
    _rate(company)
    with rls_context(None):
        assert FxRate.unscoped.count() == 0


def test_rls_blocks_insert_for_other_company(company, other_company):
    with rls_context(company.pk, role="CEO"):
        with pytest.raises(DatabaseError), transaction.atomic():
            FxRate.unscoped.bulk_create(
                [FxRate(company=other_company, currency_id="USD", rate=Decimal("1"), rate_date=dt.date(2027, 1, 1),
                        source="MANUAL")]
            )


def test_app_role_is_not_privileged():
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'fin_app'")
        assert cur.fetchone() == (False, False)


def test_fx_rate_history_is_immutable(company):
    rate = _rate(company)
    with pytest.raises(DatabaseError), transaction.atomic():
        FxRate.unscoped.filter(pk=rate.pk).update(rate=Decimal("1"))
    with pytest.raises(DatabaseError), transaction.atomic():
        FxRate.unscoped.filter(pk=rate.pk).delete()
    assert FxRate.unscoped.get(pk=rate.pk).rate == Decimal("10.90000000")

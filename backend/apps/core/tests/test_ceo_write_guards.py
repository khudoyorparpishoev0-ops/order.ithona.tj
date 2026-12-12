"""Второй слой правила «записывает только CEO»: БД отклоняет запись под ролью приложения в чужом контексте."""
import datetime as dt
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.utils import DatabaseError

from apps.core import rls
from apps.core.models import CompanySettings, FxRate
from apps.core.rls import rls_context

NON_CEO = ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", ""]


def _insert_rate(company, user=None):
    return FxRate.unscoped.create(company_id=company.pk, currency_id="USD", rate=Decimal("10.90000000"),
                                  rate_date=dt.date(2026, 12, 1), source="MANUAL", created_by=user)


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_fx_rate_insert_rejected_for_non_ceo_context(company, users, role):
    with pytest.raises(DatabaseError, match="row-level security"), transaction.atomic():
        with rls_context(company.pk, users[role].pk if role else None, role):
            _insert_rate(company)


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["CEO", rls.SYSTEM_ROLE])
def test_fx_rate_insert_allowed_for_ceo_and_system_context(company, users, role):
    with rls_context(company.pk, users["CEO"].pk if role == "CEO" else None, role):
        row = _insert_rate(company)
        assert FxRate.unscoped.filter(pk=row.pk).exists()


@pytest.mark.django_db
def test_fx_rate_ceo_of_other_company_still_isolated(company, other_company, users):
    with pytest.raises(DatabaseError, match="row-level security"), transaction.atomic():
        with rls_context(other_company.pk, None, "CEO"):
            # bulk_create обходит проверку компании в save(): проверяется именно БД.
            FxRate.unscoped.bulk_create([FxRate(company_id=company.pk, currency_id="USD", rate=Decimal("10.90000000"),
                                                rate_date=dt.date(2026, 12, 1), source="MANUAL")])


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_company_settings_update_is_noop_for_non_ceo_context(company, users, role):
    with rls_context(company.pk, users[role].pk if role else None, role):
        # Чтение настроек остаётся доступным (лимит нужен сервисам), запись — нет: политика скрывает строку от UPDATE.
        assert CompanySettings.unscoped.filter(company_id=company.pk).exists()
        changed = CompanySettings.unscoped.filter(company_id=company.pk).update(
            accountant_self_close_limit=Decimal("999999.00"))
    assert changed == 0
    with rls_context(company.pk, users["CEO"].pk, "CEO"):
        assert CompanySettings.unscoped.get(company_id=company.pk).accountant_self_close_limit == Decimal("0.00")


@pytest.mark.django_db
def test_company_settings_update_allowed_for_ceo_context(company, users):
    with rls_context(company.pk, users["CEO"].pk, "CEO"):
        assert CompanySettings.unscoped.filter(company_id=company.pk).update(
            accountant_self_close_limit=Decimal("500.00")) == 1


@pytest.mark.django_db
def test_currency_reference_is_read_only_for_app_role(company, users):
    from django.db import connection

    for sql in ("UPDATE core_currency SET name = 'x' WHERE code = 'USD'",
                "INSERT INTO core_currency (code, name, is_active) VALUES ('XXX', 'x', true)",
                "DELETE FROM core_currency WHERE code = 'USD'"):
        with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
            with rls_context(company.pk, users["CEO"].pk, "CEO"), connection.cursor() as cur:
                cur.execute(sql)

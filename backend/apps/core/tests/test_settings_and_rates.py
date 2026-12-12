import datetime as dt
from decimal import Decimal

import pytest

from apps.audit.models import AuditEvent
from apps.core import selectors
from apps.core.api_errors import DomainError
from apps.core.models import CompanySettings, FxRate
from conftest import as_owner

pytestmark = pytest.mark.django_db
URL = "/api/v1/settings/company"


def _rate(company, value, day, currency="USD"):
    return FxRate.unscoped.create(company=company, currency_id=currency, rate=Decimal(value), rate_date=day,
                                  source="MANUAL")


def test_get_rate_takes_latest_rate_not_after_date(company, other_company):
    _rate(company, "10.90000000", dt.date(2027, 1, 5))
    _rate(company, "10.95000000", dt.date(2027, 1, 10))
    with as_owner():
        _rate(other_company, "99.00000000", dt.date(2027, 1, 7))
    assert selectors.get_rate(company.pk, "USD", dt.date(2027, 1, 9)) == Decimal("10.90000000")
    assert selectors.get_rate(company.pk, "USD", dt.date(2027, 1, 10)) == Decimal("10.95000000")
    assert selectors.get_rate(company.pk, "USD", dt.date(2027, 2, 1)) == Decimal("10.95000000")
    assert selectors.get_rate(company.pk, "TJS", dt.date(2020, 1, 1)) == Decimal("1")
    assert isinstance(selectors.get_rate(company.pk, "USD", dt.date(2027, 1, 9)), Decimal)


def test_get_rate_never_invents_a_rate(company):
    _rate(company, "10.90000000", dt.date(2027, 1, 5))
    with pytest.raises(DomainError) as err:
        selectors.get_rate(company.pk, "USD", dt.date(2027, 1, 4))
    assert err.value.code == "fx_rate_missing"


def test_fx_limits_are_unset_by_default(company):
    obj = CompanySettings.unscoped.get(company=company)
    assert obj.fx_exchange_limit_per_operation is None and obj.fx_exchange_limit_per_day is None


def test_only_ceo_sees_and_changes_settings(api_client_for, company):
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        client = api_client_for(role)
        assert client.get(URL).status_code == 404
        assert client.patch(URL, {"accountant_self_close_limit": "5000.00"}).status_code == 404
    assert CompanySettings.unscoped.get(company=company).accountant_self_close_limit == Decimal("0.00")
    data = api_client_for("CEO").get(URL).data
    assert data["accountant_self_close_limit"] == "0.00" and data["fx_exchange_limit_per_operation"] is None


def test_change_requires_fresh_second_factor(api_client_for):
    resp = api_client_for("CEO", fresh_mfa=False).patch(URL, {"accountant_self_close_limit": "5000.00"})
    assert resp.status_code == 403 and resp.data["error"]["code"] == "mfa_step_up_required"


def test_ceo_change_is_audited_with_old_and_new_values(api_client_for, company):
    client = api_client_for("CEO")
    resp = client.patch(URL, {"fx_exchange_limit_per_operation": "20000.00", "accountant_self_close_limit": "0.00"})
    assert resp.status_code == 200 and resp.data["fx_exchange_limit_per_operation"] == "20000.00"
    ev = AuditEvent.objects.get(action="settings.company_changed")
    assert ev.company_id == company.pk and ev.actor_role == "CEO"
    assert ev.data == {"fx_exchange_limit_per_operation": {"old": None, "new": "20000.00"}}
    # Сброс лимита обратно в «не задано» тоже журналируется.
    assert client.patch(URL, {"fx_exchange_limit_per_operation": None}).data["fx_exchange_limit_per_operation"] is None
    assert AuditEvent.objects.filter(action="settings.company_changed").count() == 2


def test_invalid_values_are_rejected(api_client_for, company):
    client = api_client_for("CEO")
    assert client.patch(URL, {"fx_exchange_limit_per_day": "-1.00"}).status_code in (400, 422)
    assert client.patch(URL, {"accountant_self_close_limit": "-5"}).status_code in (400, 422)
    assert client.patch(URL, {"company": "x", "nonsense": 1}).status_code == 400
    obj = CompanySettings.unscoped.get(company=company)
    assert obj.fx_exchange_limit_per_day is None and obj.accountant_self_close_limit == Decimal("0.00")

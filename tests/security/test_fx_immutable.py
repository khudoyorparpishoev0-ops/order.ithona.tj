import datetime as dt
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.core.models import FxRate
from apps.core.rls import rls_context


def _rate(company):
    return FxRate.unscoped.create(
        company=company, currency_id="USD", rate=Decimal("10.90000000"), rate_date=dt.date(2027, 1, 5), source="NBT"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("as_app_role", [False, True])
@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE core_fx_rate SET rate = 9 WHERE id = %s",
        "UPDATE core_fx_rate SET rate_date = '2026-01-01' WHERE id = %s",
        "DELETE FROM core_fx_rate WHERE id = %s",
    ],
)
def test_historical_rate_cannot_be_changed(company, stmt, as_app_role):
    r = _rate(company)
    with pytest.raises(DatabaseError, match="immutable_row|permission denied"):
        if as_app_role:
            with rls_context(company.pk, role="CEO"), transaction.atomic(), connection.cursor() as cur:
                cur.execute(stmt, [r.pk])
        else:
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(stmt, [r.pk])
    assert FxRate.unscoped.get(pk=r.pk).rate == Decimal("10.90000000")


@pytest.mark.django_db
def test_rate_is_decimal_with_eight_places(company):
    r = FxRate.unscoped.get(pk=_rate(company).pk)
    assert isinstance(r.rate, Decimal) and r.rate.as_tuple().exponent == -8


@pytest.mark.django_db
def test_non_positive_rate_rejected(company):
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            FxRate.unscoped.create(
                company=company, currency_id="USD", rate=Decimal("0"), rate_date=dt.date(2027, 1, 5), source="MANUAL"
            )

"""D-34: дата проводки казначейства берётся из бизнес-времени момента операции (полночь Душанбе)."""
import datetime as dt

from apps.ledger.models import JournalEntry
from apps.treasury import services

from .conftest import D, as_user, fund, key

UTC = dt.UTC


def test_instant_transfer_entry_date_follows_dushanbe_midnight(company, ceo, users, acc, business_clock):
    business_clock.set(dt.datetime(2026, 11, 30, 18, 59, 59, tzinfo=UTC))  # 30.11 23:59:59 Душанбе
    fund(ceo, acc.onhand, "1000.00")
    args = {"company_id": company.pk, "actor_id": ceo.pk, "from_account_id": acc.onhand.pk,
            "to_account_id": acc.home.pk, "amount": D("100.00"), "purpose": "D-34"}
    with as_user(ceo):
        services.instant_transfer(idempotency_key=key(), **args)
        business_clock.set(dt.datetime(2026, 11, 30, 19, 0, 1, tzinfo=UTC))  # 01.12 00:00:01 Душанбе
        services.instant_transfer(idempotency_key=key(), **args)
        dates = sorted(JournalEntry.unscoped.filter(company_id=company.pk, operation_type="TRANSFER_INSTANT")
                       .values_list("entry_date", flat=True))
    assert dates == [dt.date(2026, 11, 30), dt.date(2026, 12, 1)]

"""Фикстуры казначейства. Все суммы и названия вымышленные."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.core.context import company_context
from apps.ledger.services import business_today
from apps.treasury import services
from apps.treasury.models import MoneyAccountBalance

D = Decimal


def key():
    return f"k-{uuid.uuid4()}"


def as_user(user):
    return company_context(user.company_id, user.pk, user.role)


def bal(account, base=False):
    row = MoneyAccountBalance.unscoped.get(money_account_id=account.pk)
    return row.balance_base if base else row.balance


def fund(ceo, account, amount, fx_rate=None):
    with as_user(ceo):
        return services.set_opening_balance(company_id=ceo.company_id, actor_id=ceo.pk, money_account_id=account.pk,
                                            amount=D(amount), entry_date=business_today(), idempotency_key=key(),
                                            fx_rate=fx_rate)


def make_accounts(company, users):
    ceo, cashier, accountant = users["CEO"], users["CASHIER"], users["ACCOUNTANT"]

    def mk(kind, name, currency="TJS", responsible=None):
        return services.create_money_account(company_id=company.pk, actor_id=ceo.pk, kind=kind, name=name,
                                             currency=currency, responsible_user_id=responsible and responsible.pk)

    with as_user(ceo):
        return SimpleNamespace(
            onhand=mk("CEO_ON_HAND", "Деньги у директора"), home=mk("HOME_CASH", "Домашняя касса"),
            office=mk("OFFICE_CASH", "Офисная касса", responsible=cashier),
            office_usd=mk("OFFICE_CASH", "Офисная касса USD", "USD", cashier),
            bank=mk("BANK", "Банк Тест", responsible=accountant),
            adv=mk("ACCOUNTABLE", "Подотчёт бухгалтера", responsible=accountant),
            home_usd=mk("HOME_CASH", "Домашняя касса USD", "USD"),
        )


def set_fx_limits(company, per_operation="1000000.00", per_day="5000000.00"):
    """Лимиты обмена для не-директора (по умолчанию не заданы — тогда обмен выполняет только CEO)."""
    from apps.core.models import CompanySettings
    from apps.core.selectors import get_settings

    get_settings(company.pk)
    CompanySettings.unscoped.filter(company_id=company.pk).update(
        fx_exchange_limit_per_operation=per_operation and D(per_operation),
        fx_exchange_limit_per_day=per_day and D(per_day))


@pytest.fixture
def acc(company, users):
    set_fx_limits(company)
    return make_accounts(company, users)

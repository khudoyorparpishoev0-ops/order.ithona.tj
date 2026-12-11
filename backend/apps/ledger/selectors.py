"""Чтение главной книги. Конфиденциальные строки не возвращаются ролям, отличным от CEO (приложение + RLS)."""
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.context import current_role

from .models import Account, AccountType, EntryLine, Side
from .services import ANALYTIC_FIELDS, business_today, is_period_closed

ZERO = Decimal("0.00")
DEBIT_NATURE = {AccountType.ASSET, AccountType.EXPENSE}


@dataclass(frozen=True)
class Balance:
    amount_by_currency: dict = field(default_factory=dict)
    amount_base: Decimal = ZERO


def _lines(company_id):
    qs = EntryLine.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False).exclude(account__is_confidential=True)
    return qs


def _account(company_id, code):
    qs = Account.unscoped.filter(company_id=company_id, code=code)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False)
    return qs.first()


def _aggregate(qs, debit_nature: bool) -> Balance:
    rows = qs.values("currency").annotate(
        d=Sum("amount", filter=Q(side=Side.DEBIT)), c=Sum("amount", filter=Q(side=Side.CREDIT)),
        db=Sum("amount_base", filter=Q(side=Side.DEBIT)), cb=Sum("amount_base", filter=Q(side=Side.CREDIT)),
    )
    sign = 1 if debit_nature else -1
    by_currency, base = {}, ZERO
    for r in rows:
        by_currency[r["currency"]] = sign * ((r["d"] or ZERO) - (r["c"] or ZERO))
        base += sign * ((r["db"] or ZERO) - (r["cb"] or ZERO))
    return Balance(by_currency, base)


def _check_analytics(analytics):
    unknown = set(analytics) - set(ANALYTIC_FIELDS)
    if unknown:
        raise ValueError(f"Неизвестные аналитики: {unknown}")


def account_balance(company_id, code, *, on_date: dt.date | None = None, **analytics) -> Balance:
    """Сальдо счёта в естественном знаке (актив/расход — дебетовое, остальные — кредитовое)."""
    _check_analytics(analytics)
    account = _account(company_id, code)
    if account is None:
        return Balance()
    qs = _lines(company_id).filter(account_code=code, **analytics)
    if on_date is not None:
        qs = qs.filter(entry_date__lte=on_date)
    return _aggregate(qs, account.type in DEBIT_NATURE)


def turnover(company_id, code, date_from: dt.date, date_to: dt.date, **analytics) -> dict:
    """Обороты за период: {"debit": Balance, "credit": Balance} (суммы положительные)."""
    _check_analytics(analytics)
    if _account(company_id, code) is None:
        return {"debit": Balance(), "credit": Balance()}
    qs = _lines(company_id).filter(account_code=code, entry_date__gte=date_from, entry_date__lte=date_to, **analytics)
    return {
        "debit": _aggregate(qs.filter(side=Side.DEBIT), True),
        "credit": _aggregate(qs.filter(side=Side.CREDIT), False),
    }


def trial_balance(company_id, on_date: dt.date | None = None) -> list[dict]:
    """Оборотно-сальдовая ведомость в базовой валюте: [{code, name, type, debit, credit, balance}]."""
    qs = _lines(company_id)
    if on_date is not None:
        qs = qs.filter(entry_date__lte=on_date)
    sums = {
        r["account_code"]: r
        for r in qs.values("account_code").annotate(
            d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT))
        )
    }
    accounts = Account.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        accounts = accounts.filter(is_confidential=False)
    result = []
    for acc in accounts.order_by("code"):
        d = (sums.get(acc.code) or {}).get("d") or ZERO
        c = (sums.get(acc.code) or {}).get("c") or ZERO
        balance = d - c if acc.type in DEBIT_NATURE else c - d
        result.append({"code": acc.code, "name": acc.name, "type": acc.type, "debit": d, "credit": c,
                       "balance": balance})
    return result


def posting_date_for(company_id, fact_date: dt.date, today: dt.date | None = None) -> dt.date:
    """Решение №37: дата проводки = фактическая дата операции; если её период закрыт — текущая дата
    (fact_date при этом сохраняется в проводке отдельным полем)."""
    today = today or business_today()
    if fact_date > today or is_period_closed(company_id, fact_date):
        return today
    return fact_date

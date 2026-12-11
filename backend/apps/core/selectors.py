"""Чтение справочников core для других модулей."""
import datetime as dt
from decimal import Decimal

from .api_errors import DomainError
from .models import Company, CompanySettings, FxRate


def get_rate(company_id, currency: str, on_date: dt.date) -> Decimal:
    """Курс валюты к базовой валюте компании на дату: последний курс с rate_date <= on_date.

    Для базовой валюты — 1. Если курса нет — DomainError("fx_rate_missing", 422): курс не выдумывается.
    При нескольких курсах на одну дату берётся введённый последним.
    """
    base = Company.objects.filter(pk=company_id).values_list("base_currency", flat=True).first() or "TJS"
    if currency == base:
        return Decimal("1")
    row = (
        FxRate.unscoped.filter(company_id=company_id, currency_id=currency, rate_date__lte=on_date)
        .order_by("-rate_date", "-created_at")
        .values_list("rate", flat=True)
        .first()
    )
    if row is None:
        raise DomainError("fx_rate_missing", f"Нет курса {currency} на {on_date.isoformat()}", status=422)
    return row


def get_settings(company_id) -> CompanySettings:
    obj = CompanySettings.unscoped.filter(company_id=company_id).first()
    if obj is None:
        raise DomainError("company_settings_missing", "Настройки компании не созданы", status=500)
    return obj

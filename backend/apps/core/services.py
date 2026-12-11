"""Команды core: изменение настроек компании (только CEO, с записью в аудит)."""
from django.db import transaction

from .api_errors import DomainError
from .hidden import HiddenFromRole
from .models import CompanySettings

EDITABLE_SETTINGS = (
    "accountant_self_close_limit",
    "cash_day_close_time",
    "transfer_confirm_hours",
    "accountable_report_days",
    "budget_warn_threshold_pct",
    "fx_exchange_limit_per_operation",
    "fx_exchange_limit_per_day",
)


@transaction.atomic
def update_company_settings(actor, changes: dict) -> CompanySettings:
    """Изменяет настройки компании актёра. Любое изменение журналируется: было → стало."""
    from apps.audit import services as audit

    if actor.role != "CEO":
        raise HiddenFromRole()
    unknown = set(changes) - set(EDITABLE_SETTINGS)
    if unknown:
        raise DomainError("unknown_setting", f"Неизвестные настройки: {sorted(unknown)}", status=400)
    obj = CompanySettings.unscoped.select_for_update().get(company_id=actor.company_id)
    diff = {}
    for name, value in changes.items():
        old = getattr(obj, name)
        if old != value:
            diff[name] = {"old": None if old is None else str(old), "new": None if value is None else str(value)}
            setattr(obj, name, value)
    if diff:
        obj.full_clean(exclude=["company"])
        obj.save(update_fields=list(diff))
        audit.record("settings.company_changed", object_type="company_settings", object_id=obj.pk, data=diff)
    return obj

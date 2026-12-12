"""Фоновые задачи казначейства. Обычные функции: повторный запуск ничего не дублирует."""
import datetime as dt

from celery import shared_task

from apps.core.timeutils import business_today

from . import fx


@shared_task(name="apps.treasury.tasks.load_nbt_rates")
def load_nbt_rates(company_ids=None, on_date=None):
    """Курсы НБТ на дату (по умолчанию — сегодня по Душанбе) для каждой компании, в контексте SYSTEM.

    company_ids — список компаний; без него берутся компании, видимые соединению задачи.
    """
    from apps.core.models import Company

    day = dt.date.fromisoformat(on_date) if isinstance(on_date, str) else (on_date or business_today())
    ids = company_ids or [str(pk) for pk in Company.objects.values_list("pk", flat=True)]
    return {str(cid): fx.load_nbt_rates_system(company_id=cid, on_date=day) for cid in ids}

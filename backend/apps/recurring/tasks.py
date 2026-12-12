"""Фоновая задача формирования заявок по графикам. Обычная функция: повторный запуск ничего не дублирует."""
from celery import shared_task

from . import services


@shared_task(name="apps.recurring.tasks.generate_due_requests")
def generate_due_requests(company_ids=None):
    """company_ids — список компаний; без него берутся все компании, видимые соединению задачи."""
    from apps.core.models import Company

    ids = company_ids or [str(pk) for pk in Company.objects.values_list("pk", flat=True)]
    return {str(cid): services.generate_for_company(cid) for cid in ids}

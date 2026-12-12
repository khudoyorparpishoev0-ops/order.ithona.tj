"""Фоновая задача формирования заявок по графикам. Обычная функция: повторный запуск ничего не дублирует."""
from celery import shared_task

from apps.core import rls
from apps.core import selectors as core_selectors

from . import services


@shared_task(name="apps.recurring.tasks.generate_due_requests")
def generate_due_requests(company_ids=None):
    """company_ids — список компаний; без него — все активные компании (служебный контекст SYSTEM: под ролью
    приложения без контекста RLS список компаний пуст). Каждая компания обрабатывается в своём контексте."""
    if company_ids:
        ids = [str(c) for c in company_ids]
    else:
        with rls.rls_context(None, role=rls.SYSTEM_ROLE):
            ids = [str(pk) for pk in core_selectors.system_company_ids()]
    return {cid: services.generate_for_company(cid) for cid in ids}

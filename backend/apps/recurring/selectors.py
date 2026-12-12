"""Чтение графиков. CEO видит все; остальные — только графики, где они ответственные."""
from apps.core.context import current_role, current_user_id

from .models import RecurringOccurrence, RecurringSchedule


def visible_schedules():
    qs = RecurringSchedule.objects.select_related("expense_category", "supplier")
    if current_role() == "CEO":
        return qs
    return qs.filter(responsible_id=current_user_id()).exclude(status="DRAFT")


def occurrences(schedule):
    return RecurringOccurrence.objects.filter(schedule=schedule).select_related("payment_request")

"""Чтение уведомлений: пользователь видит только свои (приложение + RLS)."""
from apps.core.context import current_role, current_user_id

from .models import Notification


def my_notifications():
    qs = Notification.objects.filter(recipient_id=current_user_id())
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False)
    return qs


def unread_count() -> int:
    """Счётчик считает только собственные уведомления, поэтому не раскрывает закрытые объекты."""
    return my_notifications().filter(read_at__isnull=True).count()

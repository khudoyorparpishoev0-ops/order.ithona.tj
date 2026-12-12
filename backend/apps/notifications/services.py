"""Создание и прочтение уведомлений. Тексты с суммами не формируются: клиент строит текст из кода и параметров."""
import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.core.api_errors import DomainError

from . import selectors
from .models import Kind, Notification, Severity

log = logging.getLogger(__name__)
# В параметры уведомления не попадают суммы, остатки и реквизиты: только номера и коды.
FORBIDDEN_PARAM_KEYS = frozenset({"amount", "balance", "total", "sum", "account", "account_id", "money_account_id"})


def role_user_ids(company_id, *roles) -> list:
    """Активные пользователи компании с ролью. TODO(AGENT-01): заменить на identity.selectors, когда появится."""
    return list(get_user_model().objects.filter(company_id=company_id, role__in=roles, is_active=True)
                .values_list("pk", flat=True))


def ceo_ids(company_id) -> list:
    return role_user_ids(company_id, "CEO")


def notify(*, company_id, recipient_ids, kind, severity=Severity.INFO, params=None, object_type="", object_id="",
           is_confidential=False, dedup_key="") -> int:
    """Создаёт уведомления получателям. Конфиденциальное получает только директор — остальные отбрасываются.
    Повтор с тем же `dedup_key` для получателя не создаёт вторую запись. Возвращает число адресатов."""
    if kind not in Kind.values:
        raise ValueError(f"Неизвестный вид уведомления: {kind}")
    params = dict(params or {})
    bad = FORBIDDEN_PARAM_KEYS & set(params)
    if bad:
        raise ValueError(f"В уведомлении запрещены поля: {sorted(bad)}")
    recipients = list(dict.fromkeys(r for r in recipient_ids if r))
    if is_confidential:
        allowed = set(ceo_ids(company_id))
        recipients = [r for r in recipients if r in allowed]
    if not recipients:
        return 0
    rows = [Notification(company_id=company_id, recipient_id=r, kind=kind, severity=severity, params=params,
                         object_type=object_type, object_id=str(object_id or ""), is_confidential=is_confidential,
                         dedup_key=dedup_key[:160]) for r in recipients]
    # INSERT … ON CONFLICT DO NOTHING: автор команды не читает чужие уведомления (RLS), а повтор не дублируется.
    Notification.unscoped.bulk_create(rows, ignore_conflicts=True)
    if not is_confidential:
        from . import telegram

        telegram.enqueue(company_id, recipients, kind)
    return len(recipients)


def safe_notify(**kwargs) -> int:
    """Для слушателей: сбой уведомления не должен откатывать финансовую команду."""
    try:
        with transaction.atomic():
            return notify(**kwargs)
    except Exception:  # noqa: BLE001 — уведомление вторично по отношению к операции
        log.exception("notification failed: %s", kwargs.get("kind"))
        return 0


def mark_read(notification_id) -> Notification:
    n = selectors.my_notifications().filter(pk=notification_id).first()
    if n is None:
        raise DomainError("not_found", "Не найдено", status=404)
    if n.read_at is None:
        n.read_at = timezone.now()
        n.save(update_fields=["read_at"])
    return n


def mark_all_read() -> int:
    return selectors.my_notifications().filter(read_at__isnull=True).update(read_at=timezone.now())

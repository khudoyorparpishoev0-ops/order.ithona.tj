"""Учёт сессий пользователей: создание, продление, завершение, тайм-аут бездействия."""
import datetime as dt

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.core.http import client_ip, user_agent

from . import crypto
from .models import UserSession

TOUCH_INTERVAL = dt.timedelta(seconds=60)


def _hash(session_key: str) -> str:
    return crypto.keyed_hash("session:" + session_key)


def register(request, user) -> UserSession:
    if not request.session.session_key:
        request.session.save()
    now = timezone.now()
    return UserSession.objects.create(
        user=user, key_hash=_hash(request.session.session_key), ip=client_ip(request),
        user_agent=user_agent(request), last_seen_at=now,
    )


def register_test_session(session_key: str, user) -> UserSession:
    """Для тестовых фикстур (force_login): регистрирует сессию так же, как настоящий вход."""
    return UserSession.objects.create(user=user, key_hash=_hash(session_key), last_seen_at=timezone.now())


def current(request) -> UserSession | None:
    key = request.session.session_key
    if not key:
        return None
    # Узкий путь (SECURITY DEFINER): работает и до установки контекста компании, когда RLS скрывает таблицу.
    rows = list(UserSession.objects.raw("SELECT * FROM fin_auth_session_by_hash(%s)", [_hash(key)]))
    return rows[0] if rows else None


def _mark(row: UserSession, end_reason: str = "") -> None:
    """Продление или завершение сессии по хешу ключа — до контекста компании (проверка в middleware)."""
    with connection.cursor() as cur:
        # D-40: время — из приложения, как и в проверке простоя (validate), а не now() базы данных.
        cur.execute("SELECT fin_auth_session_mark(%s, %s, %s)", [row.key_hash, end_reason, timezone.now()])


def rotate(request, *, mfa_passed: bool = False) -> None:
    """Смена ключа сессии (после второго фактора) с сохранением записи учёта."""
    row = current(request)
    request.session.cycle_key()
    if row:
        row.key_hash = _hash(request.session.session_key)
        if mfa_passed:
            row.mfa_passed_at = timezone.now()
        row.save(update_fields=["key_hash", "mfa_passed_at"])


def rebind(request, row: UserSession | None) -> None:
    """После смены ключа сессии средствами Django (смена пароля) привязывает запись учёта к новому ключу."""
    if row:
        row.key_hash = _hash(request.session.session_key)
        row.save(update_fields=["key_hash"])


def end(row: UserSession, reason: str) -> None:
    if row.ended_at is None:
        row.ended_at = timezone.now()
        row.end_reason = reason
        row.save(update_fields=["ended_at", "end_reason"])


def end_all(user, reason: str, *, except_id=None) -> int:
    qs = UserSession.objects.filter(user=user, ended_at__isnull=True)
    if except_id:
        qs = qs.exclude(pk=except_id)
    return qs.update(ended_at=timezone.now(), end_reason=reason)


def validate(request) -> bool:
    """True, если сессия зарегистрирована, не завершена и не простаивала дольше допустимого."""
    row = current(request)
    now = timezone.now()
    if row is None or row.ended_at is not None:
        return False
    if now - row.last_seen_at > dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT):
        _mark(row, "idle_timeout")
        return False
    if now - row.last_seen_at > TOUCH_INTERVAL:
        _mark(row)
    return True

"""Ограничение частоты попыток. Счётчики — в кеше Django (в production — Redis), вне транзакций БД."""
from django.conf import settings
from django.core.cache import cache

from apps.core.api_errors import DomainError


def _key(scope: str, ident: str) -> str:
    return f"rl:{scope}:{ident}"


def hits(scope: str, ident: str) -> int:
    return int(cache.get(_key(scope, ident), 0))


def hit(scope: str, ident: str, window: int) -> int:
    key = _key(scope, ident)
    if cache.add(key, 1, timeout=window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window)
        return 1


def reset(scope: str, ident: str) -> None:
    cache.delete(_key(scope, ident))


def ensure_allowed(scope: str, ident: str, limit: int, code: str = "too_many_attempts") -> None:
    if hits(scope, ident) >= limit:
        raise DomainError(code, "Слишком много попыток. Повторите позже.", status=429)


def check_login(ip: str | None, email: str) -> None:
    ensure_allowed("login-ip", ip or "-", settings.LOGIN_RATE_PER_IP)
    ensure_allowed("login-acct", email, settings.LOGIN_FAILURES_PER_ACCOUNT)


def login_failed(ip: str | None, email: str) -> None:
    hit("login-ip", ip or "-", settings.LOGIN_RATE_WINDOW)
    hit("login-acct", email, settings.LOGIN_RATE_WINDOW)


def login_succeeded(email: str) -> None:
    reset("login-acct", email)


def check_mfa(user_id) -> None:
    ensure_allowed("mfa", str(user_id), settings.MFA_FAILURES_LIMIT, code="mfa_locked")


def mfa_failed(user_id) -> None:
    hit("mfa", str(user_id), settings.MFA_LOCK_WINDOW)


def mfa_succeeded(user_id) -> None:
    reset("mfa", str(user_id))

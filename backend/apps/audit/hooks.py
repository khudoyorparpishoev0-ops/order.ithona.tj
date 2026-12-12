"""Слушатели событий аудита.

Модуль-потребитель регистрирует функцию в своём AppConfig.ready():

    from apps.audit import hooks
    hooks.register_listener(on_audit_event, uid="notifications.audit")

Слушатель вызывается после сохранения события, в транзакции команды: `fn(event)`.
Ошибка слушателя не прерывает команду и не откатывает запись аудита: слушатель выполняется
в собственной точке сохранения, ошибка пишется в лог.
"""
import logging
from collections.abc import Callable

from django.db import transaction

log = logging.getLogger(__name__)

_listeners: dict[str, Callable] = {}


def register_listener(fn: Callable, *, uid: str | None = None) -> None:
    """Регистрация идемпотентна по uid (по умолчанию — полное имя функции)."""
    _listeners[uid or f"{fn.__module__}.{fn.__qualname__}"] = fn


def unregister_listener(uid: str) -> None:
    _listeners.pop(uid, None)


def notify(event) -> None:
    for uid, fn in list(_listeners.items()):
        try:
            with transaction.atomic():
                fn(event)
        except Exception:  # noqa: BLE001 — слушатель не должен ломать финансовую команду
            log.exception("audit listener failed: %s (action=%s)", uid, event.action)

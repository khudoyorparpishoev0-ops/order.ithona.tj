"""Начальное наполнение новой компании (справочники модулей).

Модуль регистрирует функцию в своём AppConfig.ready():

    from apps.core import company_bootstrap
    company_bootstrap.register(seed_defaults)        # fn(company_id) — обязана быть идемпотентной

При создании компании (post_save Company, created=True) все функции вызываются в транзакции
создания, в Python-контексте новой компании и с контекстом БД app.company_id (политики RLS).
Компании создаёт роль-владелец (команда развёртывания), не роль приложения.
"""
from collections.abc import Callable

from django.db import connection, transaction

from .context import company_context

_registry: list[Callable] = []


def register(fn: Callable) -> Callable:
    if fn not in _registry:
        _registry.append(fn)
    return fn


def registered() -> tuple[Callable, ...]:
    return tuple(_registry)


def run(company_id) -> None:
    """Повторный запуск безопасен: функции идемпотентны (например, после подключения нового модуля)."""
    with transaction.atomic(), company_context(company_id):
        with connection.cursor() as cur:
            cur.execute("SELECT current_setting('app.company_id', true)")
            previous = cur.fetchone()[0] or ""
            cur.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
        for fn in _registry:
            fn(company_id)
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('app.company_id', %s, true)", [previous])


def _on_company_saved(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        run(instance.pk)


def _ensure_settings(company_id) -> None:
    from .models import CompanySettings

    CompanySettings.unscoped.get_or_create(company_id=company_id)

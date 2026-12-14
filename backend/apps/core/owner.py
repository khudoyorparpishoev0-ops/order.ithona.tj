"""Служебные записи ролью-владельцем схемы (команды администрирования, не HTTP-запросы).

В production (`DB_APP_ROLE_LOGIN=1`) приложение соединяется ролью приложения, а владелец доступен через
псевдоним `owner` (им же выполняются миграции). В разработке и тестах соединение идёт владельцем, а роль
приложения включается `SET ROLE` / `SET SESSION AUTHORIZATION`; на время блока она снимается.
Использовать только в командах manage.py с собственной проверкой полномочий (ключ восстановления и т. п.)."""
from contextlib import contextmanager

from django.conf import settings
from django.db import connections


@contextmanager
def owner_alias():
    if "owner" in connections.databases:
        yield "owner"
        return
    conn = connections["default"]
    with conn.cursor() as cur:
        cur.execute("SELECT current_user, session_user")
        current, session = cur.fetchone()
        restore = None
        if session == settings.DB_APP_ROLE:
            cur.execute("RESET SESSION AUTHORIZATION")
            restore = f'SET SESSION AUTHORIZATION "{settings.DB_APP_ROLE}"'
        elif current == settings.DB_APP_ROLE:
            cur.execute("RESET ROLE")
            restore = f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"'
    try:
        yield "default"
    finally:
        if restore and not conn.needs_rollback:
            with conn.cursor() as cur:
                cur.execute(restore)

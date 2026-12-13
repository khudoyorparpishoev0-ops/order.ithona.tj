"""Закреплённый перечень функций SECURITY DEFINER, которые может вызывать роль приложения (D-48).

Такая функция выполняется с правами владельца и обходит RLS; новая должна появляться только осознанно —
с обновлением этого списка в том же изменении и проверкой безопасности."""
import pytest
from django.conf import settings
from django.db import connection

from conftest import as_owner

EXPECTED = [
    "core_system_company_ids",
    "fin_auth_session_by_hash",
    "fin_auth_session_mark",
    "fin_auth_user_by_email",
    "fin_auth_user_by_id",
]


@pytest.mark.django_db
def test_security_definer_functions_available_to_app_role_are_pinned():
    with as_owner(), connection.cursor() as cur:
        cur.execute(
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.prosecdef AND has_function_privilege(%s, p.oid, 'EXECUTE') "
            "ORDER BY 1", [settings.DB_APP_ROLE])
        assert [r[0] for r in cur.fetchall()] == EXPECTED

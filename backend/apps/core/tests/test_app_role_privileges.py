"""D-49: фактические права роли приложения после полного migrate (включая post_migrate) совпадают
с декларативным списком apps.core.rls для каждой таблицы схемы public."""
import pytest
from django.conf import settings
from django.db import connection

from apps.core import rls
from conftest import as_owner

PRIVS = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


@pytest.mark.django_db
def test_app_role_table_privileges_match_declared_limits():
    role = settings.DB_APP_ROLE
    with as_owner(), connection.cursor() as cur:
        revoked = rls.expected_revocations(cur)
        cur.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 1")
        tables = [r[0] for r in cur.fetchall()]
        mismatches = []
        for table in tables:
            expected = {"SELECT", "INSERT", "UPDATE", "DELETE"} - revoked.get(table, set())
            actual = set()
            for p in PRIVS:
                cur.execute("SELECT has_table_privilege(%s, %s, %s)", [role, f'public."{table}"', p])
                if cur.fetchone()[0]:
                    actual.add(p)
            if actual != expected:
                mismatches.append((table, sorted(actual), sorted(expected)))
    assert mismatches == []


@pytest.mark.django_db
def test_session_tables_limits_survive_post_migrate():
    """Конкретные ограничения D-48 действуют после обработчика выдачи прав."""
    role = settings.DB_APP_ROLE
    with as_owner(), connection.cursor() as cur:
        rls.grant_app_role(using="default")  # повторный запуск обработчика не возвращает отозванное
        def has(t, p):
            cur.execute("SELECT has_table_privilege(%s, %s, %s)", [role, t, p])
            return cur.fetchone()[0]
        assert not has("identity_user_session", "DELETE")
        assert not has("identity_ended_session_key", "UPDATE")
        assert not has("identity_ended_session_key", "DELETE")
        assert has("identity_ended_session_key", "INSERT") and has("identity_ended_session_key", "SELECT")


@pytest.mark.django_db
def test_django_service_tables_are_read_only_for_app_role_r93_f2():
    """R93-F2: журнал миграций, реестр типов и права моделей пишет только процесс миграций."""
    role = settings.DB_APP_ROLE
    with as_owner(), connection.cursor() as cur:
        rls.grant_app_role(using="default")  # повторная выдача прав не возвращает отозванное
        for table in ("django_migrations", "django_content_type", "auth_permission"):
            for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                cur.execute("SELECT has_table_privilege(%s, %s, %s)", [role, table, p])
                assert not cur.fetchone()[0], (table, p)
            cur.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", [role, table])
            assert cur.fetchone()[0], table


@pytest.mark.django_db  # внешняя транзакция теста: SET LOCAL ROLE снимается откатом, flush не нужен
def test_app_role_cannot_forge_migration_record_r93_f2():
    from django.db import DatabaseError, transaction

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
            cur.execute("INSERT INTO django_migrations (app, name, applied) VALUES ('core', '9999_forged', now())")
        with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
            cur.execute("DELETE FROM django_migrations WHERE app = 'identity'")
        cur.execute("SELECT count(*) FROM django_migrations")
        assert cur.fetchone()[0] > 0

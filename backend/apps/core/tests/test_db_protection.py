"""D-14: запрет TRUNCATE и для владельца таблиц; D-16: реестр таблиц без DELETE; режим роли приложения."""
import os

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.core import rls


@pytest.mark.django_db
@pytest.mark.parametrize("table", ["audit_event", "core_fx_rate"])
def test_owner_cannot_truncate_journal_tables(table):
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone()[0], "тест проверяет именно владельца/суперпользователя"
        with pytest.raises(DatabaseError, match="immutable_row: TRUNCATE"), transaction.atomic():
            cur.execute(f"TRUNCATE {table} CASCADE")


@pytest.mark.django_db
def test_every_immutable_table_has_truncate_guard():
    with connection.cursor() as cur:
        tables = rls.append_only_tables(cur)
        assert tables
        cur.execute("SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE t.tgname = c.relname || '_no_truncate'")
        guarded = {r[0] for r in cur.fetchall()}
    assert set(tables) <= guarded


@pytest.mark.django_db
def test_test_flush_flag_is_ignored_outside_test_database_name():
    # Флаг сеанса сам по себе запрет не снимает: функция требует ещё и имя базы test_*.
    with connection.cursor() as cur:
        cur.execute("SELECT prosrc FROM pg_proc WHERE proname = 'fin_forbid_truncate'")
        src = cur.fetchone()[0]
    assert "current_database() LIKE 'test" in src and "fin.test_flush" in src


@pytest.mark.django_db
def test_register_no_delete_revokes_delete_and_guards_truncate():
    with connection.cursor() as cur:
        cur.execute("CREATE TABLE zz_no_delete (id int)")
        cur.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON zz_no_delete TO "fin_app"')
        rls.register_no_delete("zz_no_delete")
        try:
            rls.protect_tables(cur, "fin_app")
            cur.execute("SELECT has_table_privilege('fin_app', 'zz_no_delete', 'DELETE'), "
                        "has_table_privilege('fin_app', 'zz_no_delete', 'UPDATE')")
            assert cur.fetchone() == (False, True)
            with pytest.raises(DatabaseError, match="immutable_row: TRUNCATE"), transaction.atomic():
                cur.execute("TRUNCATE zz_no_delete")
        finally:
            rls._NO_DELETE.discard("zz_no_delete")


@pytest.mark.skipif(os.environ.get("TEST_AS_APP_ROLE") != "1", reason="только в режиме TEST_AS_APP_ROLE=1")
def test_app_role_mode_requests_run_with_app_session_user(anon_client, company, settings):
    settings.ROOT_URLCONF = "apps.core.tests.urls_session_probe"
    data = anon_client.get("/session-probe").data
    assert data == {"session_user": "fin_app", "is_superuser": "off"}
    with connection.cursor() as cur:  # вне запроса тест снова владелец
        cur.execute("SELECT session_user")
        assert cur.fetchone()[0] != "fin_app"


@pytest.mark.skipif(os.environ.get("TEST_AS_APP_ROLE") != "2", reason="только в строгом режиме TEST_AS_APP_ROLE=2")
@pytest.mark.django_db
def test_strict_mode_runs_test_body_as_app_role_with_company_context(company):
    """Строгий режим: тело теста — пользователь сеанса fin_app без обхода RLS, в контексте своей компании."""
    from apps.core.models import CompanySettings

    with connection.cursor() as cur:
        cur.execute("SELECT session_user, current_setting('is_superuser'), "
                    "(SELECT rolbypassrls FROM pg_roles WHERE rolname = session_user), "
                    "current_setting('app.company_id', true)")
        assert cur.fetchone() == ("fin_app", "off", False, str(company.pk))
        # Чужая компания закрыта RLS и для прямого SQL из тела теста.
        with pytest.raises(DatabaseError), transaction.atomic():
            cur.execute("INSERT INTO core_company_settings (id, company_id) "
                        "VALUES (gen_random_uuid(), gen_random_uuid())")
    assert CompanySettings.unscoped.count() == 1

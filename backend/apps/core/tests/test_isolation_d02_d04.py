"""D-02 (RLS для пользователей и компаний) и D-04 (настоящее соединение ролью без SUPERUSER)."""
import secrets
import uuid

import psycopg
import pytest
from django.db import connection
from django.test import override_settings

from apps.audit import services as audit
from apps.core import rls
from apps.core.models import Company
from apps.identity import backends
from apps.identity.models import User
from conftest import TEST_PASSWORD, as_owner, make_company, make_user


def test_user_and_company_tables_have_forced_rls(db):
    with connection.cursor() as cur:
        cur.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('identity_user', 'core_company', 'core_idempotency_record') ORDER BY relname"
        )
        assert cur.fetchall() == [
            ("core_company", True, True), ("core_idempotency_record", True, True), ("identity_user", True, True),
        ]


def test_company_context_cannot_read_foreign_users_or_company(company, users, other_company, other_ceo):
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        assert set(User.objects.values_list("company_id", flat=True)) == {company.pk}
        assert not User.objects.filter(pk=other_ceo.pk).exists()
        assert list(Company.objects.values_list("pk", flat=True)) == [company.pk]
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM identity_user WHERE company_id = %s", [other_company.pk])
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM core_company WHERE id = %s", [other_company.pk])
            assert cur.fetchone()[0] == 0


def test_anonymous_context_sees_no_users_but_narrow_lookup_works(company, ceo):
    with rls.rls_context(None, None, None):
        assert User.objects.count() == 0
        assert Company.objects.count() == 0
        assert backends.find_by_email(ceo.email.upper()).pk == ceo.pk
        assert backends.find_by_id(ceo.pk).pk == ceo.pk
        assert backends.find_by_email("nobody@example.test") is None
        assert backends.find_by_id(uuid.uuid4()) is None


def test_foreign_user_cannot_be_modified_from_company_context(company, ceo, other_ceo):
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        assert User.objects.filter(pk=other_ceo.pk).update(full_name="взлом") == 0
        with connection.cursor() as cur:
            cur.execute("SAVEPOINT s")
            with pytest.raises(Exception, match="row-level security|permission denied"):
                cur.execute("INSERT INTO core_company (id, name, short_name, base_currency, is_active, created_at) "
                            "VALUES (%s, 'x', '', 'TJS', true, now())", [uuid.uuid4()])
            cur.execute("ROLLBACK TO SAVEPOINT s")
    with as_owner():
        other_ceo.refresh_from_db()
    assert other_ceo.full_name != "взлом"


def test_login_and_session_work_with_rls(company, ceo, anon_client):
    response = anon_client.post("/api/v1/auth/login", {"email": ceo.email, "password": TEST_PASSWORD})
    assert response.status_code == 200, response.content
    assert anon_client.get("/api/v1/auth/me").status_code == 200
    ceo.refresh_from_db()
    assert ceo.last_login is not None


def test_email_of_foreign_company_is_reported_as_taken(api_client_for, other_ceo):
    response = api_client_for("CEO").post("/api/v1/users", {
        "email": other_ceo.email, "password": "Another-strong-pass-1", "role": "ACCOUNTANT", "full_name": "X",
    })
    assert response.status_code == 409 and response.json()["error"]["code"] == "email_taken"


@pytest.mark.db_owner("компании создаёт только владелец схемы")
def test_company_bootstrap_runs_registered_seeds(db):
    from apps.core import company_bootstrap
    from apps.core.models import CompanySettings

    seen = []
    fn = company_bootstrap.register(lambda company_id: seen.append(company_id))
    try:
        new = Company.objects.create(name="ООО «Новая»")
        assert seen == [new.pk]
        assert CompanySettings.unscoped.filter(company=new).count() == 1
        company_bootstrap.run(new.pk)  # повторный запуск безопасен
        assert CompanySettings.unscoped.filter(company=new).count() == 1
    finally:
        company_bootstrap._registry.remove(fn)


@pytest.mark.db_owner("проверяет соединение владельца-суперпользователя")
def test_check_db_security_reports_superuser_connection(db):
    problems = rls.db_role_problems()
    assert any("SUPERUSER" in p for p in problems)  # тесты идут под владельцем-суперпользователем
    assert not any("таблица" in p for p in problems), problems


def test_anonymous_requests_are_throttled_before_permission_checks(db, anon_client):
    with override_settings(ANON_API_RATE_LIMIT=5):
        codes = [anon_client.get("/api/v1/users").status_code for _ in range(7)]
        body = anon_client.get("/api/v1/users").json()
    assert codes[:5] == [403] * 5 and codes[5:] == [429, 429]
    assert body["error"]["code"] == "throttled"


def test_authenticated_requests_are_not_counted_as_anonymous(api_client_for):
    client = api_client_for("CEO")
    with override_settings(ANON_API_RATE_LIMIT=2):
        assert [client.get("/api/v1/auth/me").status_code for _ in range(5)] == [200] * 5


@pytest.fixture
def app_login_role(django_db_blocker):
    """Временная роль входа — член fin_app (NOSUPERUSER, NOBYPASSRLS), как роль приложения в production."""
    name, password = f"fin_t_{uuid.uuid4().hex[:12]}", secrets.token_urlsafe(18)
    with connection.cursor() as cur:
        cur.execute(f"CREATE ROLE {name} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE fin_app "
                    f"PASSWORD '{password}'")
    cfg = connection.settings_dict
    conn = psycopg.connect(dbname=cfg["NAME"], user=name, password=password, host=cfg["HOST"], port=cfg["PORT"],
                           autocommit=True)
    try:
        yield conn
    finally:
        conn.close()
        with connection.cursor() as cur:
            cur.execute(f"DROP ROLE IF EXISTS {name}")


def _one(conn, sql, params=None):
    return conn.execute(sql, params).fetchone()[0]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_real_connection_as_app_role_enforces_rls_and_immutability(app_login_role):
    """D-04: проверки через настоящее соединение роли без SUPERUSER — без SET ROLE и без обёрток приложения."""
    a, b = make_company("ООО «А»"), make_company("ООО «Б»")
    ceo_a, ceo_b = make_user(a, "CEO"), make_user(b, "CEO")
    for c, u in ((a, ceo_a), (b, ceo_b)):
        with rls.rls_context(c.pk, u.pk, "CEO"):
            audit.record("test.event", object_type="probe")
    conn = app_login_role
    assert conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone() == (
        False, False)

    # Без контекста: ни пользователей, ни компаний, ни журнала, ни настроек.
    for table in ("identity_user", "core_company", "audit_event", "core_company_settings", "core_fx_rate"):
        assert _one(conn, f"SELECT count(*) FROM {table}") == 0, table

    # Узкий путь входа работает и возвращает ровно одну запись по точному адресу.
    assert _one(conn, "SELECT count(*) FROM fin_auth_user_by_email(%s)", [ceo_b.email]) == 1
    assert _one(conn, "SELECT count(*) FROM fin_auth_user_by_email('%')") == 0

    # Контекст компании А: видна только А.
    with conn.transaction():
        conn.execute("SELECT set_config('app.company_id', %s, true), set_config('app.role', 'CEO', true)", [str(a.pk)])
        assert conn.execute("SELECT DISTINCT company_id FROM identity_user").fetchall() == [(a.pk,)]
        assert conn.execute("SELECT id FROM core_company").fetchall() == [(a.pk,)]
        assert _one(conn, "SELECT count(*) FROM identity_user WHERE company_id = %s", [b.pk]) == 0
        assert _one(conn, "SELECT count(*) FROM audit_event WHERE company_id = %s", [b.pk]) == 0
        assert _one(conn, "SELECT count(*) FROM audit_event") >= 1
        assert conn.execute("UPDATE identity_user SET role = 'CEO' WHERE company_id = %s", [b.pk]).rowcount == 0

    # Запрещённые действия: журнал неизменяем, RLS не снять, роль не сменить, компанию не создать.
    forbidden = [
        "UPDATE audit_event SET action = 'x'",
        "DELETE FROM audit_event",
        "TRUNCATE audit_event",
        "ALTER TABLE identity_user DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE audit_event DISABLE TRIGGER ALL",
        "SET ROLE fin_owner",
        "INSERT INTO core_company (id, name, short_name, base_currency, is_active, created_at) "
        f"VALUES ('{uuid.uuid4()}', 'x', '', 'TJS', true, now())",
        "SELECT set_config('app.company_id', '" + str(a.pk) + "', false); UPDATE core_company SET name = 'x'",
        "CREATE ROLE fin_evil SUPERUSER",
    ]
    for sql in forbidden:
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute(sql)
    conn.execute("RESET app.company_id")

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.db import DatabaseError, connection, transaction
from django.test import override_settings

from apps.audit import services as audit
from apps.audit.models import AuditEvent
from apps.core import rls
from apps.core.models import Sequence
from apps.core.rls import rls_context
from apps.identity.models import Role

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[3]


def _seed(company):
    with rls_context(company.pk, None, "CEO"):
        Sequence(key="probe").save()
        audit.record("test.event", object_type="x")


@override_settings(ROOT_URLCONF="apps.core.tests.urls_probe")
def test_request_without_context_runs_as_app_role_and_sees_no_company_data(anon_client, company):
    _seed(company)
    assert Sequence.unscoped.count() == 1  # владелец (вне запроса) строку видит
    data = anon_client.get("/probe").data
    assert data["db_user"] == "fin_app" and data["company"] == "" and data["role"] == ""
    assert data["sequences"] == 0 and data["settings"] == 0 and data["audit_company_events"] == 0


@override_settings(ROOT_URLCONF="apps.core.tests.urls_probe")
def test_every_authenticated_request_runs_as_app_role_in_own_company(api_client_for, company, other_company):
    _seed(company)
    _seed(other_company)
    for role in Role.values:
        data = api_client_for(role).get("/probe").data
        assert (data["db_user"], data["company"], data["role"]) == ("fin_app", str(company.pk), role)
        assert data["py_company"] == str(company.pk)
        assert data["sequences"] == 1 and data["settings"] == 1  # только своя компания


@override_settings(ROOT_URLCONF="apps.core.tests.urls_probe")
def test_password_only_session_still_runs_as_app_role(api_client_for, company):
    data = api_client_for(Role.CASHIER, mfa_ok=False).get("/probe").data
    assert data["db_user"] == "fin_app" and data["company"] == str(company.pk)


def test_app_role_is_not_privileged():
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname='fin_app'")
        assert cur.fetchone() == (False, False, False, False)


def test_app_role_has_no_delete_or_truncate_on_journal_tables(company):
    _seed(company)
    with connection.cursor() as cur:
        tables = rls.append_only_tables(cur)
        assert {"audit_event", "identity_login_attempt"} <= set(tables)
        for table in tables:
            cur.execute("SELECT has_table_privilege('fin_app', %s, 'DELETE'), "
                        "has_table_privilege('fin_app', %s, 'TRUNCATE'), "
                        "has_table_privilege('fin_app', %s, 'INSERT')", [table] * 3)
            assert cur.fetchone() == (False, False, True), table
        cur.execute("SELECT count(*) FROM information_schema.role_table_grants "
                    "WHERE grantee='fin_app' AND privilege_type='TRUNCATE'")
        assert cur.fetchone()[0] == 0
    for sql in ("DELETE FROM audit_event", "TRUNCATE audit_event"):
        with pytest.raises(DatabaseError, match="permission denied"), rls_context(company.pk, None, "CEO"):
            with connection.cursor() as cur:
                cur.execute(sql)
    assert AuditEvent.objects.filter(company=company).count() == 1


def test_confidential_policy_helpers_are_equivalent():
    assert rls.confidential_policy_sql("t") == rls.ceo_only_policy_sql("t")
    forward, reverse = rls.confidential_policy_sql("ledger_x")
    assert "AS RESTRICTIVE" in forward and "current_setting('app.role', true) = 'CEO'" in forward
    assert reverse.startswith("DROP POLICY")


@pytest.mark.db_owner("создаёт временную таблицу и политику (DDL)")
def test_confidential_policy_hides_rows_from_non_ceo(company):
    """Политика на временной таблице: строку с is_confidential видит только CEO."""
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("CREATE TABLE zz_conf (id int, company_id uuid, is_confidential boolean)")
            cur.execute(rls.enable_rls_sql("zz_conf")[0])
            cur.execute(rls.confidential_policy_sql("zz_conf")[0])
            cur.execute('GRANT SELECT, INSERT ON zz_conf TO "fin_app"')
            cur.execute("INSERT INTO zz_conf VALUES (1, %s, false), (2, %s, true)", [company.pk, company.pk])

        def visible(role):
            with rls_context(company.pk, None, role), connection.cursor() as cur:
                cur.execute("SELECT id FROM zz_conf ORDER BY id")
                return [r[0] for r in cur.fetchall()]

        assert visible("CEO") == [1, 2]
        for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", None):
            assert visible(role) == [1], role
        with pytest.raises(DatabaseError), transaction.atomic(), rls_context(company.pk, None, "ACCOUNTANT"):
            with connection.cursor() as cur:
                cur.execute("INSERT INTO zz_conf VALUES (3, %s, true)", [company.pk])
        transaction.set_rollback(True)


def test_denied_request_is_audited_although_request_transaction_rolls_back(api_client_for, users, company):
    resp = api_client_for(Role.REQUESTER).post("/api/v1/users", {})
    assert resp.status_code == 404  # для роли ресурс «не существует», но попытка журналируется
    ev = AuditEvent.objects.get(action="security.access_denied")
    assert ev.company_id == company.pk and ev.actor_id == users[Role.REQUESTER].pk and ev.actor_role == "REQUESTER"
    assert ev.data["path"] == "/api/v1/users" and ev.data["method"] == "POST"
    assert audit.verify_chain(company.pk).ok


def test_security_headers_on_api_response(anon_client):
    resp = anon_client.get("/api/v1/auth/csrf")
    csp = resp["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert resp["X-Frame-Options"] == "DENY" and resp["X-Content-Type-Options"] == "nosniff"
    assert resp["Cache-Control"] == "no-store" and resp["Referrer-Policy"] == "same-origin"
    assert "Permissions-Policy" in resp


PRIVILEGED = ("DB_PASSWORD", "DB_OWNER_PASSWORD", "DB_MIGRATE_PASSWORD", "POSTGRES_PASSWORD",
              "PGPASSWORD", "PGPASSFILE", "PGSERVICEFILE")


def _prod_env(**extra):
    """Окружение веб-процесса production: пароль приложения есть, пароля владельца нет (R-93)."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DJANGO_", "MFA_", "ALLOW_DEBUG", "DB_APP_", "FIN_")) and k not in PRIVILEGED
           and not (k.endswith("_FILE") and k[:-5] in PRIVILEGED)}
    env.update({
        "DJANGO_SETTINGS_MODULE": "config.settings", "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "t3st-only-" + "k9Zq" * 15, "DB_APP_PASSWORD": "test-only-app",
        "MFA_ENCRYPTION_KEY": "dGVzdC1vbmx5LWtleS10ZXN0LW9ubHkta2V5LTEyMzQ=", "CACHE_BACKEND": "locmem",
        "DJANGO_ALLOWED_HOSTS": "finance.example.test",
    })
    env.update(extra)
    return env


def _run(args, env):
    return subprocess.run([sys.executable, *args], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)


def test_production_settings_pass_deploy_check():
    result = _run(["manage.py", "check", "--deploy", "--fail-level", "WARNING"], _prod_env())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no issues" in result.stdout


def test_production_settings_values():
    code = ("from django.conf import settings as s; import django; django.setup(); "
            "print(s.DEBUG, s.SECURE_HSTS_SECONDS, s.SECURE_HSTS_INCLUDE_SUBDOMAINS, s.SECURE_SSL_REDIRECT, "
            "s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SESSION_COOKIE_HTTPONLY, s.SESSION_COOKIE_SAMESITE, "
            "s.X_FRAME_OPTIONS, 'django.contrib.admin' in s.INSTALLED_APPS)")
    result = _run(["-c", code], _prod_env())
    expected = ["False", "31536000", "True", "True", "True", "True", "True", "Lax", "DENY", "False"]
    assert result.stdout.split() == expected, result.stderr


def test_production_requires_secrets_from_environment():
    for missing in ("DJANGO_SECRET_KEY", "DB_APP_PASSWORD", "MFA_ENCRYPTION_KEY"):
        env = _prod_env()
        del env[missing]
        result = _run(["manage.py", "check"], env)
        assert result.returncode != 0 and missing in result.stderr, missing
    # Пароль владельца обязателен процессу миграций и запрещён веб-процессу (R-93).
    result = _run(["manage.py", "check"], _prod_env(FIN_PROCESS_ROLE="migrate"))
    assert result.returncode != 0 and "DB_PASSWORD" in result.stderr
    assert _run(["manage.py", "check"], _prod_env(FIN_PROCESS_ROLE="migrate", DB_PASSWORD="test-only")).returncode == 0
    result = _run(["manage.py", "check"], _prod_env(DB_PASSWORD="test-only"))
    assert result.returncode != 0 and "R-93" in result.stderr


def test_app_server_refuses_to_start_in_debug():
    for module in ("config.wsgi", "config.asgi"):
        debug = _run(["-c", f"import {module}"], _prod_env(DJANGO_DEBUG="1"))
        assert debug.returncode != 0 and "ALLOW_DEBUG_SERVER" in debug.stderr
        assert _run(["-c", f"import {module}"], _prod_env(DJANGO_DEBUG="1", ALLOW_DEBUG_SERVER="1")).returncode == 0
        assert _run(["-c", f"import {module}"], _prod_env()).returncode == 0


def test_production_connects_as_app_role_and_migrates_as_owner():
    """D-04 + R-93: веб-процесс production соединяется только ролью приложения и псевдонима владельца не имеет;
    права владельца — только у процесса миграций (FIN_PROCESS_ROLE=migrate) с собственным паролем."""
    code = ("from django.conf import settings as s; d = s.DATABASES; "
            "print(d['default']['USER'], 'owner' in d)")
    result = _run(["-c", code], _prod_env())
    assert result.stdout.split() == ["fin_app", "False"], result.stderr
    refused = _run(["manage.py", "check"], _prod_env(DB_APP_ROLE_LOGIN="0"))
    assert refused.returncode != 0 and "DB_APP_ROLE_LOGIN" in refused.stderr
    code = ("from django.conf import settings as s; d = s.DATABASES; "
            "print(d['default']['USER'], d['owner']['USER'])")
    result = _run(["-c", code], _prod_env(FIN_PROCESS_ROLE="migrate", DB_USER="fin_owner", DB_PASSWORD="test-only"))
    assert result.stdout.split() == ["fin_owner", "fin_owner"], result.stderr


def test_ssl_redirect_switch_behind_nginx_keeps_https_policy():
    """В контуре compose редирект HTTP→HTTPS делает nginx; backend его не дублирует, остальное — без изменений."""
    code = ("from django.conf import settings as s; import django; django.setup(); "
            "print(s.SECURE_SSL_REDIRECT, s.SECURE_HSTS_SECONDS, s.SECURE_PROXY_SSL_HEADER[0], "
            "s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_REDIRECT_EXEMPT)")
    result = _run(["-c", code], _prod_env(DJANGO_SECURE_SSL_REDIRECT="0"))
    assert result.stdout.split() == ["False", "31536000", "HTTP_X_FORWARDED_PROTO", "True", "True", "['^healthz$']"], (
        result.stderr)


def test_healthz_is_not_redirected_even_with_ssl_redirect_on():
    """Проверка живости контейнера идёт по http://127.0.0.1:8000/healthz: при включённом редиректе она не 301."""
    code = ("import django; django.setup(); from django.test import Client; "
            "from django.conf import settings as s; assert s.SECURE_SSL_REDIRECT; "
            "c = Client(HTTP_HOST='finance.example.test', raise_request_exception=False); "
            "print(c.get('/healthz').status_code, c.get('/api/v1/auth/me').status_code)")
    result = _run(["-c", code], _prod_env())
    codes = result.stdout.split()
    assert codes and codes[1] == "301", result.stdout + result.stderr  # остальное по HTTP — редирект на HTTPS
    # Не редирект; 200 или отказ из-за недоступной в этом процессе БД (учётные данные вымышленные).
    assert codes[0] != "301" and codes[0] in {"200", "500", "503"}, result.stdout + result.stderr

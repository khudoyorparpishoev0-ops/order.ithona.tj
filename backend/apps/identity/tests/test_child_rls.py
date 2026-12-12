"""RLS на дочерних таблицах учётных записей: сессии, второй фактор, резервные коды, журнал входов."""
import pytest
from django.db import connection

from apps.core import rls
from apps.identity import mfa, sessions
from apps.identity.models import LoginAttempt, RecoveryCode, TOTPDevice, UserSession
from conftest import TEST_PASSWORD, as_owner, client_for, enroll_totp

pytestmark = pytest.mark.django_db
TABLES = ["identity_login_attempt", "identity_recovery_code", "identity_totp_device", "identity_user_session"]


def test_child_tables_have_forced_rls():
    with connection.cursor() as cur:
        cur.execute("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = ANY(%s) "
                    "ORDER BY relname", [TABLES])
        assert cur.fetchall() == [(t, True, True) for t in TABLES]
    assert not [p for p in rls.db_role_problems() if "identity_" in p]


def _seed(user):
    enroll_totp(user)
    mfa.generate_recovery_codes(user)
    sessions.register_test_session(f"key-{user.pk}", user)
    LoginAttempt.objects.create(user=user, email=user.email, stage="PASSWORD", success=True)


def test_company_context_sees_only_own_rows(company, ceo, other_ceo):
    _seed(ceo)
    with as_owner():  # данные чужой компании и «анонимная» попытка — подготовка, не действие приложения
        _seed(other_ceo)
        LoginAttempt.objects.create(user=None, email="nobody@example.test", stage="PASSWORD", success=False)
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        for model in (TOTPDevice, RecoveryCode, UserSession, LoginAttempt):
            owners = set(model.objects.values_list("user_id", flat=True))
            assert owners == {ceo.pk}, model.__name__
        with connection.cursor() as cur:
            for table in TABLES:
                cur.execute(f"SELECT count(*) FROM {table} WHERE user_id = %s", [other_ceo.pk])
                assert cur.fetchone()[0] == 0, table
        # Чужие строки нельзя ни изменить, ни удалить, ни подделать.
        assert UserSession.objects.filter(user_id=other_ceo.pk).update(end_reason="взлом") == 0
        assert TOTPDevice.objects.filter(user_id=other_ceo.pk).delete()[0] == 0
        with connection.cursor() as cur:
            cur.execute("SAVEPOINT s")
            with pytest.raises(Exception, match="row-level security"):
                cur.execute(
                    "INSERT INTO identity_recovery_code (id, user_id, code_hash, created_at) "
                    "VALUES (gen_random_uuid(), %s, 'forged', now())", [other_ceo.pk])
            cur.execute("ROLLBACK TO SAVEPOINT s")
    with as_owner():
        assert TOTPDevice.objects.filter(user=other_ceo).exists()
        assert not UserSession.objects.filter(user=other_ceo, end_reason="взлом").exists()


def test_anonymous_context_sees_nothing_but_can_log_attempts(company, ceo):
    _seed(ceo)
    with rls.rls_context(None, None, None):
        for model in (TOTPDevice, RecoveryCode, UserSession, LoginAttempt):
            assert model.objects.count() == 0, model.__name__
        LoginAttempt.objects.create(user=None, email="nobody@example.test", stage="PASSWORD", success=False)
        # Сессия до контекста находится только по точному хешу ключа.
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM fin_auth_session_by_hash(%s)", [sessions._hash(f"key-{ceo.pk}")])
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT count(*) FROM fin_auth_session_by_hash('no-such-hash')")
            assert cur.fetchone()[0] == 0
    with as_owner():
        assert LoginAttempt.objects.filter(email="nobody@example.test").count() == 1


def test_session_touch_and_idle_end_work_without_company_context(company, ceo, settings):
    row = sessions.register_test_session("k1", ceo)
    UserSession.objects.filter(pk=row.pk).update(last_seen_at=row.last_seen_at - sessions.TOUCH_INTERVAL * 3)
    stale_seen = UserSession.objects.get(pk=row.pk).last_seen_at
    with rls.rls_context(None, None, None):
        sessions._mark(UserSession.objects.model(key_hash=row.key_hash))
    assert UserSession.objects.get(pk=row.pk).last_seen_at > stale_seen
    with rls.rls_context(None, None, None):
        sessions._mark(UserSession.objects.model(key_hash=row.key_hash), "idle_timeout")
    row.refresh_from_db()
    assert row.ended_at is not None and row.end_reason == "idle_timeout"


def test_full_login_flow_and_idle_timeout_still_work(company, ceo, anon_client, settings):
    assert anon_client.post("/api/v1/auth/login", {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 200
    assert anon_client.get("/api/v1/auth/me").status_code == 200
    client = client_for(ceo)
    assert client.get("/api/v1/auth/sessions").status_code == 200
    settings.SESSION_IDLE_TIMEOUT = 0
    UserSession.objects.filter(user=ceo).update(last_seen_at="2020-01-01T00:00:00Z")
    assert client.get("/api/v1/auth/sessions").status_code == 403
    assert UserSession.objects.filter(user=ceo, end_reason="idle_timeout").count() == 1

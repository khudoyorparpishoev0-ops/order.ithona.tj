import datetime as dt

import pytest
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from apps.audit.models import AuditEvent
from apps.identity.models import LoginAttempt, Role, UserSession
from conftest import TEST_PASSWORD, as_owner, client_for

pytestmark = pytest.mark.django_db
LOGIN = "/api/v1/auth/login"
BAD = "wrong-password-000"


def test_account_lockout_after_failed_logins(anon_client, ceo):
    for _ in range(5):
        assert anon_client.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"}).status_code == 401
    # Блокировка действует и для верного пароля, и с другого адреса.
    locked = anon_client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD})
    assert locked.status_code == 429 and locked.data["error"]["code"] == "too_many_attempts"
    other_ip = APIClient(REMOTE_ADDR="203.0.113.9")
    assert other_ip.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 429
    assert LoginAttempt.objects.filter(user=ceo, success=False).count() == 5
    with as_owner():  # системная цепочка (без компании)
        assert AuditEvent.objects.filter(action="auth.login_failed").count() == 5


def test_lockout_is_uniform_for_unknown_account(anon_client):
    for _ in range(5):
        assert anon_client.post(LOGIN, {"email": "ghost@example.test", "password": BAD}).status_code == 401
    assert anon_client.post(LOGIN, {"email": "ghost@example.test", "password": "x"}).status_code == 429


def test_ip_rate_limit_across_accounts(ceo, users):
    client = APIClient(REMOTE_ADDR="198.51.100.7")
    for i in range(20):
        assert client.post(LOGIN, {"email": f"u{i}@example.test", "password": BAD}).status_code == 401
    assert client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 429
    # Другой адрес не затронут.
    other = APIClient(REMOTE_ADDR="198.51.100.8")
    assert other.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 200


def test_successful_login_resets_account_counter(anon_client, ceo):
    for _ in range(4):
        anon_client.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"})
    assert anon_client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 200
    for _ in range(4):
        assert anon_client.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"}).status_code == 401


def test_forwarded_header_is_ignored_without_trusted_proxy(ceo):
    """Подмена X-Forwarded-For не обходит ограничение по адресу."""
    for i in range(20):
        client = APIClient(REMOTE_ADDR="198.51.100.20", HTTP_X_FORWARDED_FOR=f"10.0.0.{i}")
        client.post(LOGIN, {"email": f"v{i}@example.test", "password": "wrong-password-000"})
    spoof = APIClient(REMOTE_ADDR="198.51.100.20", HTTP_X_FORWARDED_FOR="10.9.9.9")
    assert spoof.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}).status_code == 429


def test_login_journal_records_ip_and_device(ceo):
    client = APIClient(REMOTE_ADDR="203.0.113.5", HTTP_USER_AGENT="TestBrowser/1.0")
    client.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"})
    client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD})
    fail, ok = LoginAttempt.objects.filter(user=ceo).order_by("created_at")
    assert (fail.success, fail.reason) == (False, "invalid_credentials")
    assert (fail.ip, fail.user_agent) == ("203.0.113.5", "TestBrowser/1.0")
    assert (ok.success, ok.stage, ok.ip) == (True, "PASSWORD", "203.0.113.5")
    session = UserSession.objects.get(user=ceo)
    assert session.ip == "203.0.113.5" and session.user_agent == "TestBrowser/1.0" and session.mfa_passed_at is None


def test_login_journal_is_append_only(ceo, anon_client):
    from django.db import DatabaseError, transaction

    anon_client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD})
    with pytest.raises(DatabaseError), transaction.atomic():
        LoginAttempt.objects.filter(user=ceo).delete()
    with pytest.raises(DatabaseError), transaction.atomic():
        LoginAttempt.objects.filter(user=ceo).update(success=False)


def test_ceo_sees_login_journal_of_own_company_only(api_client_for, ceo, other_ceo):
    APIClient().post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD})
    APIClient().post(LOGIN, {"email": other_ceo.email, "password": TEST_PASSWORD})
    rows = api_client_for(Role.CEO).get("/api/v1/security/login-attempts").data["results"]
    assert rows and {str(r["user"]) for r in rows} == {str(ceo.pk)}


def test_bare_force_login_gives_no_access(ceo):
    """Сессия, не зарегистрированная при входе, не принимается."""
    client = APIClient()
    client.force_login(ceo)
    session = client.session
    session["mfa_ok"] = True
    session.save()
    assert client.get("/api/v1/auth/me").status_code == 403


def test_session_list_and_terminate(users):
    user = users[Role.ACCOUNTANT]
    first, second = client_for(user), client_for(user)
    rows = first.get("/api/v1/auth/sessions").data["results"]
    assert len(rows) == 2 and sum(r["current"] for r in rows) == 1
    other_id = next(r["id"] for r in rows if not r["current"])
    assert first.post(f"/api/v1/auth/sessions/{other_id}/terminate").status_code == 204
    assert second.get("/api/v1/auth/me").status_code == 403
    assert first.get("/api/v1/auth/me").status_code == 200
    assert AuditEvent.objects.filter(action="auth.session_terminated", actor_id=user.pk).exists()


def test_cannot_terminate_foreign_session(users):
    mine, theirs = client_for(users[Role.CASHIER]), client_for(users[Role.ACCOUNTANT])
    foreign = UserSession.objects.get(user=users[Role.ACCOUNTANT])
    assert mine.post(f"/api/v1/auth/sessions/{foreign.pk}/terminate").status_code == 404
    assert theirs.get("/api/v1/auth/me").status_code == 200


def test_idle_timeout_ends_session(users, settings):
    user = users[Role.CASHIER]
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    stale = timezone.now() - dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT + 1)
    UserSession.objects.filter(user=user).update(last_seen_at=stale)
    assert client.get("/api/v1/auth/me").status_code == 403
    assert UserSession.objects.get(user=user).end_reason == "idle_timeout"


def test_logout_ends_session_record(users):
    user = users[Role.CASHIER]
    client = client_for(user)
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert UserSession.objects.get(user=user).end_reason == "logout"


def test_session_key_rotates_after_second_factor_and_cookie_flags(anon_client, ceo, settings):
    from conftest import enroll_totp, totp_code

    secret = enroll_totp(ceo)
    resp = anon_client.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD})
    cookie = resp.cookies[settings.SESSION_COOKIE_NAME]
    assert cookie["httponly"] and cookie["samesite"] == "Lax"
    before = cookie.value
    verified = anon_client.post("/api/v1/auth/2fa/verify", {"code": totp_code(secret)})
    after = verified.cookies[settings.SESSION_COOKIE_NAME].value
    assert after != before
    assert UserSession.objects.filter(user=ceo, ended_at__isnull=True, mfa_passed_at__isnull=False).count() == 1
    assert before not in set(UserSession.objects.values_list("key_hash", flat=True))  # ключ хранится хешем
    stale = APIClient()
    stale.cookies[settings.SESSION_COOKIE_NAME] = before
    assert stale.get("/api/v1/auth/me").status_code == 403


def test_api_rate_limit_for_anonymous_and_user(monkeypatch, anon_client, users):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "anon", "3/min")
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "user", "4/min")
    codes = [anon_client.get("/api/v1/auth/csrf").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert anon_client.post(LOGIN, {"email": "a@example.test", "password": "x"}).status_code == 429
    client = client_for(users[Role.CASHIER])
    codes = [client.get("/api/v1/auth/me").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 200, 429]
    other = client_for(users[Role.ACCOUNTANT])  # счётчик — по учётной записи
    assert other.get("/api/v1/auth/me").status_code == 200


def test_d40_touch_and_idle_check_use_application_clock(users, settings, business_clock):
    """D-40: касание пишет время приложения; простой после касания фиксируется и при часах, отличных от БД."""
    from apps.identity.sessions import TOUCH_INTERVAL

    user = users[Role.CASHIER]
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    moment = timezone.now() - dt.timedelta(days=30)  # часы приложения заметно расходятся с now() БД
    business_clock.set(moment)
    UserSession.objects.filter(user=user).update(last_seen_at=moment - TOUCH_INTERVAL - dt.timedelta(seconds=1))
    assert client.get("/api/v1/auth/me").status_code == 200  # касание
    row = UserSession.objects.get(user=user)
    assert abs(row.last_seen_at - moment) < dt.timedelta(seconds=5), (row.last_seen_at, moment)
    business_clock.advance(dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT + 1))
    assert client.get("/api/v1/auth/me").status_code == 403
    assert UserSession.objects.get(user=user).end_reason == "idle_timeout"

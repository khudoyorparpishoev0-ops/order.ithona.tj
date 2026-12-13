"""Независимая проверка входа и сессии."""

import pytest
from backend_fixtures import TEST_PASSWORD
from rest_framework.test import APIClient

LOGIN, ME, LOGOUT, CSRF = "/api/v1/auth/login", "/api/v1/auth/me", "/api/v1/auth/logout", "/api/v1/auth/csrf"


def _csrf_client():
    c = APIClient(enforce_csrf_checks=True)
    c.get(CSRF)
    return c, c.cookies["csrftoken"].value


@pytest.mark.django_db
def test_login_requires_csrf_token(ceo):
    c = APIClient(enforce_csrf_checks=True)
    r = c.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}, format="json")
    assert r.status_code == 403


@pytest.mark.django_db
def test_unknown_user_and_wrong_password_are_indistinguishable(ceo):
    c, token = _csrf_client()
    a = c.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"}, format="json", HTTP_X_CSRFTOKEN=token)
    b = c.post(
        LOGIN, {"email": "nobody@example.test", "password": "wrong-password-000"}, format="json", HTTP_X_CSRFTOKEN=token
    )
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


@pytest.mark.django_db
def test_password_alone_does_not_give_full_session(ceo, settings):
    assert settings.MFA_REQUIRED is True, "в тестовых настройках 2FA должна быть обязательной"
    c, token = _csrf_client()
    r = c.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token)
    assert r.status_code == 200 and r.json()["mfa_required"] is True
    me = c.get(ME)
    assert me.status_code == 200 and me.json()["full_session"] is False


@pytest.mark.django_db
def test_password_only_session_is_rejected_by_role_permissions(ceo, rf):
    from apps.identity.permissions import MFA_SESSION_KEY, FullSession, IsCEO

    req = rf.get("/")
    req.user, req.session = ceo, {MFA_SESSION_KEY: False}
    assert not FullSession().has_permission(req, None)
    assert not IsCEO().has_permission(req, None)
    req.session = {MFA_SESSION_KEY: True}
    assert IsCEO().has_permission(req, None)


@pytest.mark.django_db
def test_inactive_user_cannot_login(ceo):
    type(ceo).objects.filter(pk=ceo.pk).update(is_active=False)
    c, token = _csrf_client()
    r = c.post(LOGIN, {"email": ceo.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token)
    assert r.status_code == 401


@pytest.mark.django_db
def test_logout_invalidates_session(api_client_for):
    c = api_client_for("ACCOUNTANT")
    assert c.get(ME).status_code == 200
    assert c.post(LOGOUT).status_code == 204
    assert c.get(ME).status_code in (401, 403)


@pytest.mark.django_db
def test_me_does_not_leak_sensitive_fields(api_client_for):
    body = str(api_client_for("CASHIER").get(ME).json()).lower()
    # Флаг must_change_password — не секрет; проверяется отсутствие самих секретов и их полей.
    body = body.replace("must_change_password", "")
    for word in ("password", "argon2", "secret", "totp", "recovery"):
        assert word not in body


@pytest.mark.django_db
def test_password_is_stored_with_argon2(ceo):
    assert ceo.password.startswith("argon2")


@pytest.mark.django_db
def test_failed_login_is_audited_without_password(ceo):
    from apps.audit.models import AuditEvent

    c, token = _csrf_client()
    c.post(LOGIN, {"email": ceo.email, "password": "wrong-password-000"}, format="json", HTTP_X_CSRFTOKEN=token)
    from backend_fixtures import as_owner

    with as_owner():  # наблюдатель читает системное событие (company_id IS NULL скрыто RLS от fin_app)
        ev = AuditEvent.objects.filter(action="auth.login_failed").order_by("-seq").first()
    assert ev is not None, "неудачный вход не попал в журнал"
    assert "wrong-password-000" not in str(ev.data)

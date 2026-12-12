import pytest

from apps.audit.models import AuditEvent
from apps.identity import mfa
from apps.identity.models import Role, TOTPDevice, User, UserSession
from conftest import TEST_PASSWORD, as_owner, client_for, enroll_totp, make_user

pytestmark = pytest.mark.django_db
NEW = {"email": "New.User@example.test", "password": "Temp-password-98765", "role": "ACCOUNTANT", "full_name": "Новый"}


def test_ceo_creates_user_with_temporary_password(api_client_for, company, ceo):
    resp = api_client_for(Role.CEO).post("/api/v1/users", NEW)
    assert resp.status_code == 201 and resp.data["email"] == "new.user@example.test"
    assert "password" not in resp.data
    user = User.objects.get(email="new.user@example.test")
    assert user.company_id == company.pk and user.must_change_password and user.check_password(NEW["password"])
    ev = AuditEvent.objects.get(action="user.created", object_id=str(user.pk))
    assert ev.actor_id == ceo.pk and ev.company_id == company.pk and "password" not in str(ev.data)


@pytest.mark.parametrize("role", [Role.CASHIER, Role.ACCOUNTANT, Role.CHIEF_ENGINEER, Role.REQUESTER])
def test_non_ceo_cannot_manage_users(api_client_for, users, role):
    client, target = api_client_for(role), users[Role.REQUESTER]
    assert client.get("/api/v1/users").status_code == 404
    assert client.post("/api/v1/users", NEW).status_code == 404
    assert client.get(f"/api/v1/users/{target.pk}").status_code == 404
    for action in ("block", "unblock", "change-role", "reset-2fa", "set-password", "terminate-sessions"):
        assert client.post(f"/api/v1/users/{target.pk}/{action}", {"role": "CASHIER"}).status_code == 404
    assert client.get("/api/v1/security/login-attempts").status_code == 404
    # Ответ неотличим от несуществующего маршрута/объекта.
    missing = client.get("/api/v1/users/00000000-0000-7000-8000-000000000000")
    assert missing.status_code == 404 and missing.data == client.get(f"/api/v1/users/{target.pk}").data
    assert not User.objects.filter(email="new.user@example.test").exists()
    # Отказ записан в аудит, хотя транзакция запроса откатилась.
    assert AuditEvent.objects.filter(action="security.access_denied", actor_id=users[role].pk).count() >= 9


def test_anonymous_cannot_manage_users(anon_client):
    assert anon_client.get("/api/v1/users").status_code == 403
    assert anon_client.post("/api/v1/users", NEW).status_code == 403


def test_ceo_role_cannot_be_assigned(api_client_for, users):
    client = api_client_for(Role.CEO)
    resp = client.post("/api/v1/users", {**NEW, "role": "CEO"})
    assert resp.status_code == 422 and resp.data["error"]["code"] == "ceo_role_not_assignable"
    target = users[Role.CASHIER]
    resp = client.post(f"/api/v1/users/{target.pk}/change-role", {"role": "CEO"})
    assert resp.status_code == 422
    assert User.objects.filter(role=Role.CEO, company=target.company).count() == 1


def test_unknown_role_and_duplicate_email_rejected(api_client_for, users):
    client = api_client_for(Role.CEO)
    assert client.post("/api/v1/users", {**NEW, "role": "ADMIN"}).status_code == 400
    dup = client.post("/api/v1/users", {**NEW, "email": users[Role.CASHIER].email})
    assert dup.status_code == 409 and dup.data["error"]["code"] == "email_taken"
    assert client.post("/api/v1/users", {**NEW, "password": "123"}).status_code == 400


def test_ceo_account_is_protected_from_api_changes(api_client_for, ceo):
    client = api_client_for(Role.CEO)
    for action in ("block", "change-role", "reset-2fa", "set-password", "terminate-sessions"):
        resp = client.post(f"/api/v1/users/{ceo.pk}/{action}", {"role": "CASHIER", "password": "Temp-password-98765"})
        assert resp.status_code == 409 and resp.data["error"]["code"] == "ceo_account_protected", action
    ceo.refresh_from_db()
    assert ceo.is_active and ceo.role == Role.CEO


def test_block_cuts_access_immediately_and_unblock_restores_login(api_client_for, users, anon_client):
    target = users[Role.CASHIER]
    victim = client_for(target)
    assert victim.get("/api/v1/auth/me").status_code == 200
    ceo_client = api_client_for(Role.CEO)
    resp = ceo_client.post(f"/api/v1/users/{target.pk}/block")
    assert resp.status_code == 200 and resp.data["is_active"] is False
    assert victim.get("/api/v1/auth/me").status_code == 403
    assert not UserSession.objects.filter(user=target, ended_at__isnull=True).exists()
    assert anon_client.post("/api/v1/auth/login", {"email": target.email, "password": TEST_PASSWORD}).status_code == 401
    assert ceo_client.post(f"/api/v1/users/{target.pk}/unblock").data["is_active"] is True
    assert anon_client.post("/api/v1/auth/login", {"email": target.email, "password": TEST_PASSWORD}).status_code == 200
    actions = set(AuditEvent.objects.filter(object_id=str(target.pk)).values_list("action", flat=True))
    assert {"user.blocked", "user.unblocked"} <= actions


def test_change_role_ends_sessions_and_is_audited(api_client_for, users):
    target = users[Role.REQUESTER]
    victim = client_for(target)
    resp = api_client_for(Role.CEO).post(f"/api/v1/users/{target.pk}/change-role", {"role": "ACCOUNTANT"})
    assert resp.status_code == 200 and resp.data["role"] == "ACCOUNTANT"
    assert victim.get("/api/v1/auth/me").status_code == 403
    ev = AuditEvent.objects.get(action="user.role_changed", object_id=str(target.pk))
    assert ev.data["old"] == "REQUESTER" and ev.data["new"] == "ACCOUNTANT"


def test_reset_2fa_removes_device_and_codes(api_client_for, users):
    target = users[Role.ACCOUNTANT]
    enroll_totp(target)
    mfa.generate_recovery_codes(target)
    victim = client_for(target)
    resp = api_client_for(Role.CEO).post(f"/api/v1/users/{target.pk}/reset-2fa")
    assert resp.status_code == 200 and resp.data["mfa_enrolled"] is False
    assert not TOTPDevice.objects.filter(user=target).exists() and not target.recovery_codes.exists()
    assert victim.get("/api/v1/auth/me").status_code == 403
    assert AuditEvent.objects.filter(action="user.mfa_reset", object_id=str(target.pk)).exists()


def test_set_password_forces_change(api_client_for, users):
    target = users[Role.CASHIER]
    resp = api_client_for(Role.CEO).post(f"/api/v1/users/{target.pk}/set-password", {"password": "Temp-password-98765"})
    assert resp.status_code == 200 and resp.data["requires_credential_change"] is True
    target.refresh_from_db()
    assert target.check_password("Temp-password-98765")
    assert AuditEvent.objects.filter(action="user.password_reset", object_id=str(target.pk)).exists()


def test_user_of_other_company_is_invisible(api_client_for, other_company, other_ceo, company):
    foreign = make_user(other_company, Role.CASHIER)
    client = api_client_for(Role.CEO)
    listed = {u["id"] for u in client.get("/api/v1/users").data["results"]}
    assert str(foreign.pk) not in listed and str(other_ceo.pk) not in listed and len(listed) == 5
    assert client.get(f"/api/v1/users/{foreign.pk}").status_code == 404
    assert client.post(f"/api/v1/users/{foreign.pk}/block").status_code == 404
    with as_owner():
        foreign.refresh_from_db()
    assert foreign.is_active
    ev = AuditEvent.objects.filter(action="security.foreign_object", company=company)
    assert ev.count() == 2 and ev.first().object_id == str(foreign.pk)


def test_unknown_action_is_404(api_client_for, users):
    resp = api_client_for(Role.CEO).post(f"/api/v1/users/{users[Role.CASHIER].pk}/delete")
    assert resp.status_code == 404


def test_no_user_deletion_endpoint_and_no_admin(api_client_for, users):
    client = api_client_for(Role.CEO)
    assert client.delete(f"/api/v1/users/{users[Role.CASHIER].pk}").status_code == 405
    assert client.get("/admin/").status_code == 404
    from django.conf import settings

    assert "django.contrib.admin" not in settings.INSTALLED_APPS
    assert not hasattr(User, "is_superuser") and not hasattr(User, "is_staff")

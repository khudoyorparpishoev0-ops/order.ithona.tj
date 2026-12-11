import time

import pytest
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.identity import crypto, mfa
from apps.identity.models import LoginAttempt, RecoveryCode, Role, TOTPDevice
from conftest import TEST_PASSWORD, enroll_totp, totp_code

pytestmark = pytest.mark.django_db
PROTECTED = "/api/v1/auth/sessions"  # любой ресурс, требующий полноценной сессии


def _login(client, user):
    resp = client.post("/api/v1/auth/login", {"email": user.email, "password": TEST_PASSWORD})
    assert resp.status_code == 200
    return resp


def test_enrollment_flow_and_no_api_access_without_second_factor(anon_client, ceo):
    resp = _login(anon_client, ceo)
    assert resp.data["mfa_required"] is True and resp.data["mfa_enrolled"] is False
    assert anon_client.get(PROTECTED).status_code == 403
    assert anon_client.get("/api/v1/users").status_code == 403

    setup = anon_client.post("/api/v1/auth/2fa/setup")
    secret = setup.data["secret"]
    assert setup.data["otpauth_uri"].startswith("otpauth://totp/")
    device = TOTPDevice.objects.get(user=ceo)
    assert secret not in device.secret_encrypted and crypto.decrypt(device.secret_encrypted) == secret
    assert device.confirmed_at is None
    assert anon_client.get(PROTECTED).status_code == 403  # привязка не подтверждена

    bad = anon_client.post("/api/v1/auth/2fa/confirm", {"code": "000000"})
    assert bad.status_code == 401 and bad.data["error"]["code"] == "invalid_mfa_code"
    ok = anon_client.post("/api/v1/auth/2fa/confirm", {"code": totp_code(secret)})
    assert ok.status_code == 200 and len(ok.data["recovery_codes"]) == 10 and ok.data["full_session"] is True
    assert anon_client.get(PROTECTED).status_code == 200
    assert anon_client.get("/api/v1/users").status_code == 200
    # Резервные коды в БД — только хеши.
    stored = set(RecoveryCode.objects.filter(user=ceo).values_list("code_hash", flat=True))
    assert len(stored) == 10 and not stored & set(ok.data["recovery_codes"])
    # Повторная привязка поверх подтверждённой запрещена.
    assert anon_client.post("/api/v1/auth/2fa/setup").status_code == 409
    assert AuditEvent.objects.filter(action="auth.mfa_enrolled", actor_id=ceo.pk).exists()


def test_verify_with_totp_gives_full_session_and_code_cannot_be_replayed(anon_client, users):
    user = users[Role.ACCOUNTANT]
    secret = enroll_totp(user)
    assert _login(anon_client, user).data["mfa_enrolled"] is True
    assert anon_client.get(PROTECTED).status_code == 403
    code = totp_code(secret)
    ok = anon_client.post("/api/v1/auth/2fa/verify", {"code": code})
    assert ok.status_code == 200 and ok.data["full_session"] is True
    assert anon_client.get(PROTECTED).status_code == 200
    assert LoginAttempt.objects.filter(user=user, stage="MFA", success=True).count() == 1
    # Тот же код второй раз не принимается (даже в пределах окна).
    replay = anon_client.post("/api/v1/auth/2fa/step-up", {"code": code})
    assert replay.status_code == 401
    assert AuditEvent.objects.filter(action="auth.mfa_failed", actor_id=user.pk).exists()


def test_verify_requires_password_step(anon_client):
    assert anon_client.post("/api/v1/auth/2fa/verify", {"code": "123456"}).status_code == 403


def test_verify_without_enrollment_is_rejected(anon_client, ceo):
    _login(anon_client, ceo)
    resp = anon_client.post("/api/v1/auth/2fa/verify", {"code": "123456"})
    assert resp.status_code == 409 and resp.data["error"]["code"] == "mfa_not_enrolled"
    assert anon_client.get(PROTECTED).status_code == 403


def test_code_bruteforce_is_blocked(anon_client, ceo):
    secret = enroll_totp(ceo)
    _login(anon_client, ceo)
    for _ in range(5):
        assert anon_client.post("/api/v1/auth/2fa/verify", {"code": "000000"}).status_code == 401
    # После пяти ошибок не проходит даже верный код и резервный код.
    locked = anon_client.post("/api/v1/auth/2fa/verify", {"code": totp_code(secret)})
    assert locked.status_code == 429 and locked.data["error"]["code"] == "mfa_locked"
    assert anon_client.post("/api/v1/auth/2fa/verify", {"recovery_code": "aaaa-bbbb-cccc-dddd"}).status_code == 429
    assert anon_client.get(PROTECTED).status_code == 403
    assert LoginAttempt.objects.filter(user=ceo, stage="MFA", success=False).count() == 7


def test_recovery_code_is_single_use(anon_client, ceo):
    enroll_totp(ceo)
    codes = mfa.generate_recovery_codes(ceo)
    _login(anon_client, ceo)
    ok = anon_client.post("/api/v1/auth/2fa/verify", {"recovery_code": codes[0].upper()})
    assert ok.status_code == 200 and ok.data["recovery_codes_left"] == 9
    assert anon_client.post("/api/v1/auth/logout").status_code == 204
    _login(anon_client, ceo)
    again = anon_client.post("/api/v1/auth/2fa/verify", {"recovery_code": codes[0]})
    assert again.status_code == 401
    assert anon_client.get(PROTECTED).status_code == 403


def test_verify_needs_exactly_one_of_code_or_recovery_code(anon_client, ceo):
    enroll_totp(ceo)
    _login(anon_client, ceo)
    assert anon_client.post("/api/v1/auth/2fa/verify", {}).status_code == 400
    both = anon_client.post("/api/v1/auth/2fa/verify", {"code": "123456", "recovery_code": "x"})
    assert both.status_code == 400


def test_sensitive_command_requires_fresh_second_factor(api_client_for, ceo):
    secret = enroll_totp(ceo)
    client = api_client_for(Role.CEO, fresh_mfa=False)
    payload = {"email": "new@example.test", "password": "Temp-password-98765", "role": "REQUESTER"}
    assert client.get("/api/v1/users").status_code == 200  # чтение — без повторного кода
    denied = client.post("/api/v1/users", payload)
    assert denied.status_code == 403 and denied.data["error"]["code"] == "mfa_step_up_required"
    assert client.post("/api/v1/auth/2fa/step-up", {"code": "000000"}).status_code == 401
    assert client.post("/api/v1/users", payload).status_code == 403
    assert client.post("/api/v1/auth/2fa/step-up", {"code": totp_code(secret)}).status_code == 200
    assert client.post("/api/v1/users", payload).status_code == 201


def test_fresh_second_factor_expires(api_client_for, ceo, settings):
    client = api_client_for(Role.CEO)
    session = client.session
    session["mfa_at"] = time.time() - settings.MFA_FRESH_SECONDS - 5
    session.save()
    resp = client.post("/api/v1/auth/2fa/recovery-codes/regenerate")
    assert resp.status_code == 403 and resp.data["error"]["code"] == "mfa_step_up_required"


def test_sensitive_commands_locked_during_recovery_cooldown(api_client_for, ceo):
    ceo.sensitive_locked_until = timezone.now() + timezone.timedelta(hours=1)
    ceo.save()
    resp = api_client_for(Role.CEO).post("/api/v1/auth/2fa/recovery-codes/regenerate")
    assert resp.status_code == 403 and resp.data["error"]["code"] == "recovery_cooldown"


def test_regenerate_recovery_codes_invalidates_old(api_client_for, ceo):
    old = mfa.generate_recovery_codes(ceo)
    resp = api_client_for(Role.CEO).post("/api/v1/auth/2fa/recovery-codes/regenerate")
    assert resp.status_code == 200 and len(resp.data["recovery_codes"]) == 10
    assert not set(old) & set(resp.data["recovery_codes"])
    with pytest.raises(Exception, match="Неверный код"):
        mfa.use_recovery_code(ceo, old[0])


def test_secret_unreadable_with_other_key(ceo, settings):
    from cryptography.fernet import Fernet

    enroll_totp(ceo)
    settings.MFA_ENCRYPTION_KEY = Fernet.generate_key().decode()
    with pytest.raises(ValueError):
        crypto.decrypt(TOTPDevice.objects.get(user=ceo).secret_encrypted)


def test_temporary_password_must_be_changed_before_access(api_client_for, users):
    user = users[Role.REQUESTER]
    user.must_change_password = True
    user.save()
    client = api_client_for(user)
    assert client.get(PROTECTED).status_code == 403
    weak = client.post("/api/v1/auth/change-password", {"current_password": TEST_PASSWORD, "new_password": "short"})
    assert weak.status_code == 400
    wrong = client.post("/api/v1/auth/change-password",
                        {"current_password": "not-the-password", "new_password": "Another-password-2468"})
    assert wrong.status_code == 401
    ok = client.post("/api/v1/auth/change-password",
                     {"current_password": TEST_PASSWORD, "new_password": "Another-password-2468"})
    assert ok.status_code == 204
    assert client.get(PROTECTED).status_code == 200
    user.refresh_from_db()
    assert user.check_password("Another-password-2468") and not user.must_change_password

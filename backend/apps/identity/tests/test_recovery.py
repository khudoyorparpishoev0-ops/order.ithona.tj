import hashlib

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.audit.services import verify_chain
from apps.identity import mfa
from apps.identity.models import Role, TOTPDevice, User, UserSession
from conftest import client_for, enroll_totp

pytestmark = pytest.mark.django_db
KEY = "offline-recovery-key-for-tests-only"


@pytest.fixture
def recovery(settings, monkeypatch):
    settings.CEO_RECOVERY_KEY_HASH = hashlib.sha256(KEY.encode()).hexdigest()
    monkeypatch.setenv("CEO_RECOVERY_KEY", KEY)


def test_recovery_resets_second_factor_of_existing_ceo(recovery, ceo, company, capsys):
    enroll_totp(ceo)
    mfa.generate_recovery_codes(ceo)
    client = client_for(ceo)
    users_before = User.objects.count()
    call_command("recover_ceo_access")
    assert User.objects.count() == users_before  # учётные записи не создаются
    assert not TOTPDevice.objects.filter(user=ceo).exists() and not ceo.recovery_codes.exists()
    assert not UserSession.objects.filter(user=ceo, ended_at__isnull=True).exists()
    assert client.get("/api/v1/auth/me").status_code == 403
    ceo.refresh_from_db()
    assert ceo.role == Role.CEO and ceo.sensitive_locked_until > timezone.now() and not ceo.must_change_password
    ev = AuditEvent.objects.get(action="security.ceo_recovery")
    assert ev.company_id == company.pk and ev.object_id == str(ceo.pk) and ev.actor_role == "SYSTEM"
    assert verify_chain(company.pk).ok
    assert "Временный пароль" not in capsys.readouterr().out


def test_recovery_cooldown_blocks_repeat(recovery, ceo):
    call_command("recover_ceo_access")
    with pytest.raises(CommandError, match="не раньше"):
        call_command("recover_ceo_access")
    assert AuditEvent.objects.filter(action="security.ceo_recovery_denied", data__reason="cooldown").count() == 1


def test_recovery_rejects_wrong_key(recovery, ceo, monkeypatch, tmp_path):
    secret = enroll_totp(ceo)
    monkeypatch.setenv("CEO_RECOVERY_KEY", "wrong")
    with pytest.raises(CommandError, match="Неверный ключ"):
        call_command("recover_ceo_access")
    bad_file = tmp_path / "key.txt"
    bad_file.write_text("also-wrong\n")
    with pytest.raises(CommandError, match="Неверный ключ"):
        call_command("recover_ceo_access", key_file=str(bad_file))
    assert TOTPDevice.objects.filter(user=ceo).exists() and secret
    assert AuditEvent.objects.filter(action="security.ceo_recovery_denied", data__reason="invalid_key").count() == 2


def test_recovery_key_from_file_and_password_reset(recovery, ceo, monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("CEO_RECOVERY_KEY")
    key_file = tmp_path / "key.txt"
    key_file.write_text(KEY + "\n")
    old_hash = ceo.password
    call_command("recover_ceo_access", key_file=str(key_file), reset_password=True, email=ceo.email)
    ceo.refresh_from_db()
    assert ceo.password != old_hash and ceo.must_change_password
    out = capsys.readouterr().out
    temp = out.split("Временный пароль (показывается один раз): ")[1].strip()
    assert ceo.check_password(temp)
    assert temp not in str(AuditEvent.objects.get(action="security.ceo_recovery").data)


def test_recovery_refuses_when_not_configured(ceo, settings, monkeypatch):
    settings.CEO_RECOVERY_KEY_HASH = ""
    monkeypatch.setenv("CEO_RECOVERY_KEY", "")
    with pytest.raises(CommandError, match="не настроено"):
        call_command("recover_ceo_access")


def test_recovery_does_not_create_or_promote_accounts(recovery, users):
    ceo = users[Role.CEO]
    ceo.is_active = False
    ceo.save()
    with pytest.raises(CommandError, match="не найден"):
        call_command("recover_ceo_access")
    with pytest.raises(CommandError, match="не найден"):
        call_command("recover_ceo_access", email=users[Role.CASHIER].email)
    assert User.objects.filter(role=Role.CEO, is_active=True).count() == 0


@pytest.mark.db_owner("серверная команда под владельцем видит директоров всех компаний")
def test_recovery_requires_email_when_several_companies(recovery, ceo, other_ceo):
    with pytest.raises(CommandError, match="--email"):
        call_command("recover_ceo_access")
    call_command("recover_ceo_access", email=other_ceo.email)
    ceo.refresh_from_db()
    assert ceo.last_recovery_at is None

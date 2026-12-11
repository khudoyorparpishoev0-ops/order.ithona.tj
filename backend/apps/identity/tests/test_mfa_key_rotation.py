import io

import pytest
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.audit.models import AuditEvent
from apps.identity import crypto, mfa
from apps.identity.models import TOTPDevice
from conftest import enroll_totp, totp_code


def _run(*args):
    out = io.StringIO()
    call_command("rotate_mfa_key", *args, stdout=out)
    return out.getvalue()


def test_rotation_reencrypts_and_codes_keep_working(ceo, settings):
    old_key = settings.MFA_ENCRYPTION_KEY
    secret = enroll_totp(ceo)
    old_token = TOTPDevice.objects.get(user=ceo).secret_encrypted
    settings.MFA_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.MFA_ENCRYPTION_KEYS_OLD = [old_key]

    assert "требуют перешифрования 1" in _run()
    assert TOTPDevice.objects.get(user=ceo).secret_encrypted == old_token  # без --apply ничего не меняется

    out = _run("--apply")
    assert "перешифровано 1" in out and secret not in out
    new_token = TOTPDevice.objects.get(user=ceo).secret_encrypted
    assert new_token != old_token and crypto.is_current(new_token)
    assert AuditEvent.objects.filter(action="identity.mfa_key_rotated", object_id=str(ceo.pk)).count() == 1

    settings.MFA_ENCRYPTION_KEYS_OLD = []  # прежний ключ убран — секрет читается новым
    assert crypto.decrypt(new_token) == secret
    mfa.verify_totp(ceo, totp_code(secret))  # не бросает
    assert "перешифровано 0" in _run("--apply")  # повтор ничего не делает


def test_rotation_refuses_when_old_key_is_missing(ceo, settings):
    enroll_totp(ceo)
    token = TOTPDevice.objects.get(user=ceo).secret_encrypted
    settings.MFA_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.MFA_ENCRYPTION_KEYS_OLD = []
    with pytest.raises(CommandError, match="Ничего не изменено"):
        _run("--apply")
    assert TOTPDevice.objects.get(user=ceo).secret_encrypted == token

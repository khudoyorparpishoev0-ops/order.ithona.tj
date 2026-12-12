"""AGENT-05: независимая проверка восстановления доступа директора (сценарий 49, задача A1-08).

Команда recover_ceo_access: только по офлайн-ключу, без создания учётных записей и смены ролей,
с завершением сессий, периодом охлаждения и записью в журнал аудита (и при отказе).
"""
import hashlib
import io

import pyotp
import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.core.rls import rls_context
from apps.identity import mfa
from apps.identity.models import TOTPDevice, User, UserSession

pytestmark = pytest.mark.django_db
KEY = "offline-recovery-key-for-tests-only-0001"


@pytest.fixture
def configured(settings, tmp_path):
    settings.CEO_RECOVERY_KEY_HASH = hashlib.sha256(KEY.encode()).hexdigest()
    good, bad = tmp_path / "k", tmp_path / "bad"
    good.write_text(KEY)
    bad.write_text(KEY + "x")
    return good, bad


def _enroll(user):
    with rls_context(user.company_id, user.pk, user.role):
        secret = mfa.begin_enrollment(user)["secret"]
        mfa.confirm_enrollment(user, pyotp.TOTP(secret).now())


def _events(kind):
    return AuditEvent.unscoped.filter(action=kind).count() if hasattr(AuditEvent, "unscoped") else \
        AuditEvent.objects.filter(action=kind).count()


def _run(**kw):
    out = io.StringIO()
    call_command("recover_ceo_access", stdout=out, **kw)
    return out.getvalue()


def test_not_configured_refuses(users, settings):
    settings.CEO_RECOVERY_KEY_HASH = ""
    with pytest.raises(CommandError, match="не настроено"):
        _run(email=users["CEO"].email)


def test_wrong_key_refused_and_audited_nothing_changes(users, configured):
    ceo = users["CEO"]
    _enroll(ceo)
    before = _events("security.ceo_recovery_denied")
    with pytest.raises(CommandError, match="Неверный ключ"):
        _run(email=ceo.email, key_file=str(configured[1]))
    assert _events("security.ceo_recovery_denied") == before + 1
    assert TOTPDevice.objects.filter(user=ceo, confirmed_at__isnull=False).exists()


def test_right_key_resets_mfa_ends_sessions_creates_no_account(users, configured):
    ceo = users["CEO"]
    _enroll(ceo)
    UserSession.objects.create(user=ceo, **_session_fields())
    n_users, roles = User.objects.count(), dict(User.objects.values_list("pk", "role"))
    out = _run(email=ceo.email, key_file=str(configured[0]), reset_password=True)
    ceo.refresh_from_db()
    assert not TOTPDevice.objects.filter(user=ceo).exists()
    assert not UserSession.objects.filter(user=ceo, ended_at__isnull=True).exists()
    assert ceo.must_change_password and ceo.sensitive_locked_until > timezone.now()
    assert User.objects.count() == n_users and dict(User.objects.values_list("pk", "role")) == roles
    assert KEY not in out and _events("security.ceo_recovery") >= 1
    # повтор в период охлаждения отклоняется и журналируется
    with pytest.raises(CommandError, match="не раньше"):
        _run(email=ceo.email, key_file=str(configured[0]))


def test_other_role_email_is_not_recoverable(users, configured):
    for role in ("ACCOUNTANT", "CASHIER"):
        with pytest.raises(CommandError):
            _run(email=users[role].email, key_file=str(configured[0]))


def _session_fields():
    return {"key_hash": hashlib.sha256(b"qa-session").hexdigest(), "ip": "127.0.0.1", "user_agent": "qa",
            "last_seen_at": timezone.now()}

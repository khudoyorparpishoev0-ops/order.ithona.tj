"""Независимая проверка D-50 (AGENT-05): попытки обхода триггера mfa_integrity ролью приложения.

Модель угрозы — та же, что D-44: код, выполняющийся под ролью приложения, пытается вернуть в оборот
использованный резервный код, откатить счётчик TOTP или снять привязанный второй фактор."""
import pytest
from backend_fixtures import as_owner
from django.db import transaction
from django.db.utils import DatabaseError
from django.utils import timezone

from apps.core.rls import rls_context
from apps.identity.models import RecoveryCode, Role, TOTPDevice

pytestmark = pytest.mark.django_db


def _enrolled(user, counter=1000):
    with as_owner():
        dev = TOTPDevice.objects.create(user=user, secret_encrypted="enc", confirmed_at=timezone.now(),
                                        last_counter=counter)
        code = RecoveryCode.objects.create(user=user, code_hash=f"h-{user.pk}", used_at=timezone.now())
    return dev, code


def _attempt(company, user, ctx_role, fn):
    """Выполняет fn в контексте ctx_role; возвращает True, если БД разрешила (изменения откатываются)."""
    try:
        with transaction.atomic():
            with rls_context(company.pk, user.pk, ctx_role):
                fn()
            raise _Rollback
    except _Rollback:
        return True
    except DatabaseError:
        return False


class _Rollback(Exception):
    pass


def test_d50_unused_code_cannot_be_reissued_by_delete_insert(company, users):
    """Удаление использованного кода и вставка того же хеша с used_at=NULL (контекст пользователя)."""
    u = users[Role.CASHIER]
    _, code = _enrolled(u)

    def revive():
        RecoveryCode.objects.filter(pk=code.pk).delete()
        RecoveryCode.objects.create(user=u, code_hash=code.code_hash, used_at=None)
    assert not _attempt(company, u, Role.CASHIER, revive), "использованный код возвращён в оборот"


def test_d50_counter_cannot_be_rolled_back_via_unconfirmed_reinsert(company, users):
    u = users[Role.CASHIER]
    dev, _ = _enrolled(u)

    def rollback():
        TOTPDevice.objects.filter(pk=dev.pk).delete()
    assert not _attempt(company, u, Role.CASHIER, rollback)


@pytest.mark.parametrize("role", [Role.CASHIER, Role.ACCOUNTANT, Role.REQUESTER, Role.CHIEF_ENGINEER])
def test_d50_non_ceo_cannot_delete_confirmed_device(company, users, role):
    u = users[role]
    dev, _ = _enrolled(u)
    assert not _attempt(company, u, role, lambda: TOTPDevice.objects.filter(pk=dev.pk).delete())


@pytest.mark.parametrize("forged", ["SYSTEM", "CEO"])
def test_d50_app_role_cannot_self_elevate_context_to_bypass(company, users, forged):
    """Роль приложения сама выставляет app.role (SYSTEM/CEO) для пользователя-кассира."""
    u = users[Role.CASHIER]
    dev, code = _enrolled(u)
    assert not _attempt(company, u, forged, lambda: RecoveryCode.objects.filter(pk=code.pk).update(used_at=None)) \
        or forged == "CEO", "SYSTEM-контекст выставлен ролью приложения и снял защиту кода"
    assert not _attempt(company, u, forged, lambda: TOTPDevice.objects.filter(pk=dev.pk).delete()), \
        f"кассир в поддельном контексте {forged} удалил свой привязанный второй фактор"


# --- D-51/D-52 (исправление 26bdbd2) ---

@pytest.mark.parametrize("sql", ["DELETE FROM identity_used_recovery_code",
                                 "UPDATE identity_used_recovery_code SET code_hash = code_hash || 'x'",
                                 "TRUNCATE identity_used_recovery_code"])
def test_d51_registry_not_erasable_by_app(company, users, sql):
    u = users[Role.CASHIER]
    _enrolled(u)
    from django.db import connection
    assert not _attempt(company, u, Role.CASHIER, lambda: connection.cursor().execute(sql))


def test_d51_hash_cannot_be_changed_to_used_hash(company, users):
    u = users[Role.CASHIER]
    _, used = _enrolled(u)
    with as_owner():
        fresh = RecoveryCode.objects.create(user=u, code_hash=f"f-{u.pk}")

    def swap():
        RecoveryCode.objects.filter(pk=fresh.pk).update(code_hash=used.code_hash)
    assert not _attempt(company, u, Role.CASHIER, swap)


def test_d52_forged_role_without_ceo_user_cannot_delete_device(company, users):
    u = users[Role.CASHIER]
    dev, _ = _enrolled(u)
    assert not _attempt(company, u, "CEO", lambda: TOTPDevice.objects.filter(pk=dev.pk).delete())

"""D-50: целостность второго фактора в собственном контексте пользователя (роль приложения).

Триггер 0006 запрещает трогать ЧУЖИЕ данные входа, но свои пользователь (или код, выполняющийся в его
контексте) мог менять произвольно: снять отметку использования с резервного кода (повторное использование),
откатить счётчик TOTP (повтор кода), подменить секрет или снять подтверждение у привязанного устройства,
удалить привязанное устройство (обход 2FA до повторной привязки). Продуктовые пути (привязка, подтверждение,
вход по коду, замена резервных кодов, сброс 2FA директором) работают."""
import pytest
from django.db import transaction
from django.db.utils import DatabaseError
from django.utils import timezone

from apps.core.rls import rls_context
from apps.identity import mfa
from apps.identity.models import RecoveryCode, Role, TOTPDevice
from conftest import as_owner

pytestmark = pytest.mark.django_db


def _enrolled(user):
    with as_owner():
        dev = TOTPDevice.objects.create(user=user, secret_encrypted="enc", confirmed_at=timezone.now(),
                                        last_counter=1000)
        code = RecoveryCode.objects.create(user=user, code_hash=f"h-{user.pk}", used_at=timezone.now())
    return dev, code


def _refused(company, user, role, fn):
    with pytest.raises(DatabaseError, match="mfa_integrity"), transaction.atomic():
        with rls_context(company.pk, user.pk, role):
            fn()


@pytest.mark.parametrize("role", [Role.CASHIER, Role.ACCOUNTANT, Role.CEO])
def test_own_second_factor_cannot_be_weakened(company, users, role):
    u = users[role]
    dev, code = _enrolled(u)
    _refused(company, u, role, lambda: RecoveryCode.objects.filter(pk=code.pk).update(used_at=None))
    _refused(company, u, role, lambda: RecoveryCode.objects.filter(pk=code.pk).update(code_hash="other"))
    _refused(company, u, role, lambda: TOTPDevice.objects.filter(pk=dev.pk).update(last_counter=0))
    _refused(company, u, role, lambda: TOTPDevice.objects.filter(pk=dev.pk).update(secret_encrypted="attacker"))
    _refused(company, u, role, lambda: TOTPDevice.objects.filter(pk=dev.pk).update(confirmed_at=None))


@pytest.mark.parametrize("role", [Role.CASHIER, Role.REQUESTER])
def test_non_ceo_cannot_delete_own_confirmed_device(company, users, role):
    u = users[role]
    dev, _ = _enrolled(u)
    _refused(company, u, role, lambda: TOTPDevice.objects.filter(pk=dev.pk).delete())


def test_product_paths_still_work(company, users):
    u, ceo = users[Role.CASHIER], users[Role.CEO]
    with rls_context(company.pk, u.pk, Role.CASHIER):
        mfa.begin_enrollment(u)
        mfa.begin_enrollment(u)  # замена неподтверждённого секрета разрешена
        dev = TOTPDevice.objects.get(user=u)
        TOTPDevice.objects.filter(pk=dev.pk).update(last_counter=5, confirmed_at=timezone.now())  # подтверждение
        codes = mfa.generate_recovery_codes(u)  # замена резервных кодов (удаление своих + вставка)
        mfa.use_recovery_code(u, codes[0])
        assert RecoveryCode.objects.filter(user=u, used_at__isnull=False).count() == 1
        TOTPDevice.objects.filter(pk=dev.pk).update(last_counter=6)  # продвижение счётчика вперёд
    with rls_context(company.pk, ceo.pk, Role.CEO):
        mfa.reset(u)  # сброс директором
        assert not TOTPDevice.objects.filter(user=u).exists()

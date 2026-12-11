"""Второй фактор: TOTP и одноразовые резервные коды."""
import secrets
import time

import pyotp
from django.db import transaction
from django.utils import timezone

from apps.core.api_errors import DomainError

from . import crypto, ratelimit
from .models import RecoveryCode, TOTPDevice, User

ISSUER = "IT-HONA FINANCE"
RECOVERY_CODES = 10
STEP = 30


def is_enrolled(user: User) -> bool:
    return TOTPDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()


def begin_enrollment(user: User) -> dict:
    """Создаёт (или заменяет неподтверждённый) секрет. Подтверждённое устройство так не заменить."""
    if is_enrolled(user):
        raise DomainError("mfa_already_enrolled", "Второй фактор уже привязан", status=409)
    secret = pyotp.random_base32()
    TOTPDevice.objects.update_or_create(
        user=user, defaults={"secret_encrypted": crypto.encrypt(secret), "confirmed_at": None, "last_counter": 0}
    )
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=ISSUER)
    return {"secret": secret, "otpauth_uri": uri}


def _match_counter(secret: str, code: str, last_counter: int) -> int | None:
    """Возвращает номер шага TOTP, если код верен и ещё не использован (окно ±1 шаг)."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp = pyotp.TOTP(secret)
    current = int(time.time()) // STEP
    for counter in (current, current - 1, current + 1):
        if counter > last_counter and secrets.compare_digest(totp.at(counter * STEP), code):
            return counter
    return None


def _check_code(user: User, code: str, *, require_confirmed: bool) -> None:
    ratelimit.check_mfa(user.pk)
    device = TOTPDevice.objects.select_for_update().filter(user=user).first()
    if device is None or (require_confirmed and device.confirmed_at is None):
        raise DomainError("mfa_not_enrolled", "Второй фактор не привязан", status=409)
    counter = _match_counter(crypto.decrypt(device.secret_encrypted), code, device.last_counter)
    if counter is None:
        ratelimit.mfa_failed(user.pk)
        raise DomainError("invalid_mfa_code", "Неверный код", status=401)
    device.last_counter = counter
    if device.confirmed_at is None:
        device.confirmed_at = timezone.now()
    device.save(update_fields=["last_counter", "confirmed_at"])
    ratelimit.mfa_succeeded(user.pk)


@transaction.atomic
def confirm_enrollment(user: User, code: str) -> list[str]:
    if is_enrolled(user):
        raise DomainError("mfa_already_enrolled", "Второй фактор уже привязан", status=409)
    _check_code(user, code, require_confirmed=False)
    return generate_recovery_codes(user)


@transaction.atomic
def verify_totp(user: User, code: str) -> None:
    _check_code(user, code, require_confirmed=True)


@transaction.atomic
def generate_recovery_codes(user: User) -> list[str]:
    """Заменяет все резервные коды. Открытые значения возвращаются один раз и нигде не хранятся."""
    RecoveryCode.objects.filter(user=user).delete()
    codes = ["-".join(secrets.token_hex(2) for _ in range(4)) for _ in range(RECOVERY_CODES)]
    RecoveryCode.objects.bulk_create([RecoveryCode(user=user, code_hash=crypto.keyed_hash(c)) for c in codes])
    return codes


@transaction.atomic
def use_recovery_code(user: User, code: str) -> None:
    ratelimit.check_mfa(user.pk)
    normalized = (code or "").strip().lower()
    row = (
        RecoveryCode.objects.select_for_update()
        .filter(user=user, code_hash=crypto.keyed_hash(normalized), used_at__isnull=True)
        .first()
    )
    if row is None:
        ratelimit.mfa_failed(user.pk)
        raise DomainError("invalid_mfa_code", "Неверный код", status=401)
    row.used_at = timezone.now()
    row.save(update_fields=["used_at"])
    ratelimit.mfa_succeeded(user.pk)


@transaction.atomic
def reset(user: User) -> None:
    """Сброс второго фактора: устройство и резервные коды удаляются, пользователь привяжет заново."""
    TOTPDevice.objects.filter(user=user).delete()
    RecoveryCode.objects.filter(user=user).delete()
    ratelimit.mfa_succeeded(user.pk)

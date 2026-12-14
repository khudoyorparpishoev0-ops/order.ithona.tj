"""Ротация ключа шифрования секретов второго фактора.

Порядок: 1) новый ключ — в MFA_ENCRYPTION_KEY, прежний — в MFA_ENCRYPTION_KEYS_OLD (через запятую);
2) `manage.py rotate_mfa_key` — отчёт, сколько секретов зашифровано прежним ключом;
3) `manage.py rotate_mfa_key --apply` — перешифровать; 4) убрать прежний ключ из окружения.
Команда выполняется ролью-владельцем (как миграции): обходит все компании. Секреты не выводятся.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.audit import services as audit
from apps.core.rls import SYSTEM_ROLE, rls_context
from apps.identity import crypto
from apps.identity.models import TOTPDevice


class Command(BaseCommand):
    help = "Перешифровывает секреты 2FA действующим ключом MFA_ENCRYPTION_KEY"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="выполнить перешифрование (без флага — только отчёт)")

    def handle(self, *args, **options):
        with transaction.atomic():
            devices = list(TOTPDevice.objects.select_for_update().select_related("user").order_by("pk"))
            stale, broken = [], []
            for device in devices:
                if crypto.is_current(device.secret_encrypted):
                    continue
                try:
                    new_token = crypto.reencrypt(device.secret_encrypted)
                except ValueError:
                    broken.append(device)
                    continue
                stale.append((device, new_token))
            if broken:
                raise CommandError(
                    f"Не расшифровываются секреты {len(broken)} устройств: прежний ключ не указан в "
                    "MFA_ENCRYPTION_KEYS_OLD. Ничего не изменено."
                )
            if options["apply"]:
                for device, new_token in stale:
                    device.secret_encrypted = new_token
                    # Служебный контекст SYSTEM: секрет привязанного устройства меняется только так (D-50).
                    with rls_context(device.user.company_id, None, SYSTEM_ROLE):
                        device.save(update_fields=["secret_encrypted"])
                    audit.record("identity.mfa_key_rotated", company_id=device.user.company_id, actor_id=None,
                                 object_type="user", object_id=device.user_id)
        verb = "перешифровано" if options["apply"] else "требуют перешифрования"
        self.stdout.write(f"MFA_KEY_ROTATION: всего {len(devices)}, {verb} {len(stale)}")

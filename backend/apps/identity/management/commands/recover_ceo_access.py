"""Аварийное восстановление доступа генерального директора (потеря устройства 2FA или пароля).

Запускается только на сервере. Требует офлайн-ключ, SHA-256 которого задан в CEO_RECOVERY_KEY_HASH.
Учётных записей не создаёт и роли не меняет: сбрасывает второй фактор существующего директора.
"""
import datetime as dt
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.audit import services as audit
from apps.core.owner import owner_alias
from apps.core.rls import rls_context
from apps.identity import backends, ratelimit, sessions
from apps.identity.models import RecoveryCode, Role, TOTPDevice, User


class Command(BaseCommand):
    help = "Сбрасывает второй фактор (и по запросу пароль) существующего генерального директора."

    def add_arguments(self, parser):
        parser.add_argument("--email", help="Адрес директора (обязателен, если компаний несколько)")
        parser.add_argument("--key-file", help="Файл с офлайн-ключом (иначе переменная CEO_RECOVERY_KEY)")
        parser.add_argument("--reset-password", action="store_true", help="Выдать временный пароль")

    def handle(self, *args, **opts):
        expected = (settings.CEO_RECOVERY_KEY_HASH or "").strip().lower()
        if not expected:
            raise CommandError("Восстановление не настроено: не задан CEO_RECOVERY_KEY_HASH")
        ceo = self._find_ceo(opts.get("email"))
        key = self._read_key(opts.get("key_file"))
        given = hashlib.sha256(key.encode()).hexdigest()
        if not key or not hmac.compare_digest(given, expected):
            self._audit(ceo, "security.ceo_recovery_denied", reason="invalid_key")
            raise CommandError("Неверный ключ восстановления")
        now = timezone.now()
        cooldown = dt.timedelta(hours=settings.CEO_RECOVERY_COOLDOWN_HOURS)
        if ceo.last_recovery_at and now - ceo.last_recovery_at < cooldown:
            self._audit(ceo, "security.ceo_recovery_denied", reason="cooldown")
            allowed = ceo.last_recovery_at + cooldown
            raise CommandError(f"Повторное восстановление возможно не раньше {allowed:%Y-%m-%d %H:%M} UTC")

        temp_password = None
        # Сброс привязанного второго фактора — ролью-владельцем (D-52): триггер mfa_integrity не пускает роль
        # приложения ни по какому значению app.role; команда сама проверила ключ восстановления.
        with owner_alias() as db:
            TOTPDevice.objects.using(db).filter(user_id=ceo.pk).delete()
            RecoveryCode.objects.using(db).filter(user_id=ceo.pk).delete()
        ratelimit.mfa_succeeded(ceo.pk)
        with rls_context(ceo.company_id, None, None):
            ended = sessions.end_all(ceo, "ceo_recovery")
            ceo.last_recovery_at = now
            # Период охлаждения: чувствительные команды недоступны, пока директор не убедится, что доступ у него.
            ceo.sensitive_locked_until = now + cooldown
            fields = ["last_recovery_at", "sensitive_locked_until"]
            if opts.get("reset_password"):
                temp_password = secrets.token_urlsafe(18)
                ceo.set_password(temp_password)
                ceo.must_change_password = True
                fields += ["password", "must_change_password"]
            ceo.save(update_fields=fields)
            audit.record(
                "security.ceo_recovery", company_id=ceo.company_id, actor_role="SYSTEM", object_type="user",
                object_id=ceo.pk, data={"password_reset": bool(temp_password), "sessions_ended": ended},
            )
        self.stdout.write(f"Второй фактор сброшен для {ceo.email}. Завершено сессий: {ended}.")
        self.stdout.write(f"Чувствительные команды заблокированы до {ceo.sensitive_locked_until:%Y-%m-%d %H:%M} UTC.")
        if temp_password:
            self.stdout.write(f"Временный пароль (показывается один раз): {temp_password}")

    @staticmethod
    def _find_ceo(email):
        if email:
            # Узкий путь (функция БД): работает и под ролью приложения, когда RLS скрывает таблицу.
            user = backends.find_by_email(email)
            found = [user] if user is not None and user.role == Role.CEO and user.is_active else []
        else:
            found = list(User.objects.filter(role=Role.CEO, is_active=True)[:2])
        if not found:
            raise CommandError(
                "Активный генеральный директор не найден (учётные записи командой не создаются; "
                "под ролью приложения укажите --email)"
            )
        if len(found) > 1:
            raise CommandError("Найдено несколько директоров: укажите --email")
        return found[0]

    @staticmethod
    def _read_key(key_file):
        if key_file:
            try:
                return Path(key_file).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise CommandError(f"Файл ключа не читается: {exc}") from exc
        return os.environ.get("CEO_RECOVERY_KEY", "").strip()

    @staticmethod
    def _audit(ceo, action, **data):
        with rls_context(ceo.company_id, None, None):
            audit.record(action, company_id=ceo.company_id, actor_role="SYSTEM", object_type="user",
                         object_id=ceo.pk, data=data)

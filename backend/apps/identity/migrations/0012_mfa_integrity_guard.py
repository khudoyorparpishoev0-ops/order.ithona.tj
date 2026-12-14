"""D-50: целостность собственного второго фактора — триггер BEFORE UPDATE OR DELETE.

Для роли приложения (в любом контексте, кроме служебного SYSTEM; владелец схемы — восстановление доступа
директора — не ограничивается):
- `identity_recovery_code`: использованный код нельзя «вернуть» (`used_at` после установки не меняется),
  хеш кода и владелец не меняются. Удаление своих кодов разрешено — это замена набора.
- `identity_totp_device`: счётчик `last_counter` не уменьшается; у подтверждённого устройства нельзя
  сменить секрет, владельца или снять подтверждение; удалить подтверждённое устройство может только CEO
  (сброс 2FA). Неподтверждённое устройство пользователь заменяет сам (повторная привязка).
Ошибка — `mfa_integrity: …` (insufficient_privilege). Обратимо."""
from django.conf import settings
from django.db import migrations

APP = settings.DB_APP_ROLE or "fin_app"

FORWARD = f"""
CREATE OR REPLACE FUNCTION fin_mfa_integrity_guard() RETURNS trigger LANGUAGE plpgsql
  SET search_path = public, pg_temp AS $$
DECLARE v_role text := current_setting('app.role', true);
BEGIN
  IF current_user <> '{APP}' OR v_role = 'SYSTEM' THEN RETURN COALESCE(NEW, OLD); END IF;
  IF TG_TABLE_NAME = 'identity_recovery_code' THEN
    IF TG_OP = 'UPDATE' AND (NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.code_hash IS DISTINCT FROM OLD.code_hash
        OR (OLD.used_at IS NOT NULL AND NEW.used_at IS DISTINCT FROM OLD.used_at)) THEN
      RAISE EXCEPTION 'mfa_integrity: резервный код нельзя изменить или вернуть в оборот'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  ELSE
    IF TG_OP = 'DELETE' THEN
      IF OLD.confirmed_at IS NOT NULL AND v_role IS DISTINCT FROM 'CEO' THEN
        RAISE EXCEPTION 'mfa_integrity: привязанный второй фактор сбрасывает только директор'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
    ELSIF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.last_counter < OLD.last_counter
        OR (OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at
            OR NEW.secret_encrypted IS DISTINCT FROM OLD.secret_encrypted)) THEN
      RAISE EXCEPTION 'mfa_integrity: привязанный второй фактор нельзя ослабить'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
DROP TRIGGER IF EXISTS recovery_code_mfa_integrity ON identity_recovery_code;
CREATE TRIGGER recovery_code_mfa_integrity BEFORE UPDATE OR DELETE ON identity_recovery_code
  FOR EACH ROW EXECUTE FUNCTION fin_mfa_integrity_guard();
DROP TRIGGER IF EXISTS totp_device_mfa_integrity ON identity_totp_device;
CREATE TRIGGER totp_device_mfa_integrity BEFORE UPDATE OR DELETE ON identity_totp_device
  FOR EACH ROW EXECUTE FUNCTION fin_mfa_integrity_guard();
"""

REVERSE = """
DROP TRIGGER IF EXISTS recovery_code_mfa_integrity ON identity_recovery_code;
DROP TRIGGER IF EXISTS totp_device_mfa_integrity ON identity_totp_device;
DROP FUNCTION IF EXISTS fin_mfa_integrity_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0011_session_key_never_reused")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

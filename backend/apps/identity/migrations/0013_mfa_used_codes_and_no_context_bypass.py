"""D-51 и D-52 (вердикт AGENT-05 по D-50).

D-51: использованный резервный код возвращался в оборот удалением строки и вставкой того же хеша с
`used_at = NULL`. Реестр использованных хешей `identity_used_recovery_code` пополняется триггером, как только
у кода появляется `used_at`; вставка кода (или смена хеша) с хешем из реестра отклоняется. Права роли
приложения на реестр — только SELECT, INSERT (`apps.core.rls.APP_TABLE_PRIVILEGE_LIMITS`).

D-52: триггер mfa_integrity пропускал контекст `app.role = 'SYSTEM'`, а роль приложения выставляет его сама
(`set_config`). Исключение по `app.role` убрано. Удаление привязанного устройства разрешено, только если
пользователь контекста (`app.user_id`) действительно директор по записи `identity_user` той же компании,
а не по одному `app.role`. Служебные команды (`recover_ceo_access`, `rotate_mfa_key`) выполняют эти записи
ролью-владельцем (`apps.core.owner.owner_alias`), на которую триггер не действует. Обратимо."""
from django.conf import settings
from django.db import migrations

APP = settings.DB_APP_ROLE or "fin_app"

GUARD = """
CREATE OR REPLACE FUNCTION fin_mfa_integrity_guard() RETURNS trigger LANGUAGE plpgsql
  SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user <> '{app}' {system_bypass}THEN RETURN COALESCE(NEW, OLD); END IF;
  IF TG_TABLE_NAME = 'identity_recovery_code' THEN
    IF TG_OP = 'UPDATE' AND (NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.code_hash IS DISTINCT FROM OLD.code_hash
        OR (OLD.used_at IS NOT NULL AND NEW.used_at IS DISTINCT FROM OLD.used_at)) THEN
      RAISE EXCEPTION 'mfa_integrity: резервный код нельзя изменить или вернуть в оборот'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  ELSE
    IF TG_OP = 'DELETE' THEN
      IF OLD.confirmed_at IS NOT NULL AND {ceo_check} THEN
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
"""

CEO_BY_RECORD = ("NOT EXISTS (SELECT 1 FROM identity_user u WHERE u.id = "
                 "NULLIF(current_setting('app.user_id', true), '')::uuid AND u.role = 'CEO' AND u.is_active "
                 "AND u.company_id = (SELECT owner.company_id FROM identity_user owner WHERE owner.id = OLD.user_id))")

FORWARD = GUARD.format(app=APP, system_bypass="", ceo_check=CEO_BY_RECORD) + f"""
CREATE TABLE IF NOT EXISTS identity_used_recovery_code (
  code_hash varchar(64) PRIMARY KEY,
  used_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO identity_used_recovery_code (code_hash, used_at)
  SELECT code_hash, used_at FROM identity_recovery_code WHERE used_at IS NOT NULL ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION fin_recovery_code_register_use() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.used_at IS NOT NULL THEN
    INSERT INTO identity_used_recovery_code (code_hash, used_at) VALUES (NEW.code_hash, NEW.used_at)
      ON CONFLICT DO NOTHING;
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS recovery_code_register_use ON identity_recovery_code;
CREATE TRIGGER recovery_code_register_use AFTER INSERT OR UPDATE OF used_at ON identity_recovery_code
  FOR EACH ROW EXECUTE FUNCTION fin_recovery_code_register_use();

CREATE OR REPLACE FUNCTION fin_recovery_code_not_used() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM identity_used_recovery_code WHERE code_hash = NEW.code_hash) THEN
    RAISE EXCEPTION 'mfa_integrity: использованный резервный код не выпускается повторно'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS recovery_code_not_used ON identity_recovery_code;
CREATE TRIGGER recovery_code_not_used BEFORE INSERT OR UPDATE OF code_hash ON identity_recovery_code
  FOR EACH ROW EXECUTE FUNCTION fin_recovery_code_not_used();
"""

REVERSE = """
DROP TRIGGER IF EXISTS recovery_code_not_used ON identity_recovery_code;
DROP TRIGGER IF EXISTS recovery_code_register_use ON identity_recovery_code;
DROP FUNCTION IF EXISTS fin_recovery_code_not_used();
DROP FUNCTION IF EXISTS fin_recovery_code_register_use();
DROP TABLE IF EXISTS identity_used_recovery_code;
""" + GUARD.format(app=APP, system_bypass="OR current_setting('app.role', true) = 'SYSTEM' ",
                   ceo_check="current_setting('app.role', true) IS DISTINCT FROM 'CEO'")


class Migration(migrations.Migration):
    dependencies = [("identity", "0012_mfa_integrity_guard")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

"""Второй слой: чужой пароль, чужая 2FA (устройство и резервные коды) и чужие сессии — только CEO.

До этого правило держал только сервис (SECURITY_POLICY §16e). Триггер срабатывает, когда под ролью приложения
действует вошедший пользователь (app.user_id задан) и меняет данные входа ДРУГОГО пользователя, не будучи CEO.
Свои данные пользователь меняет сам (смена пароля, привязка 2FA, выход из своих сессий). Операции до входа
(app.user_id пуст: проверка пароля и его перехеширование, вход по коду) и служебный контекст SYSTEM, а также
владелец схемы (восстановление доступа директора) не ограничиваются.
"""
from django.conf import settings
from django.db import migrations

FN = r"""
CREATE OR REPLACE FUNCTION fin_foreign_credentials_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_role text := current_setting('app.role', true);
  v_actor text := NULLIF(current_setting('app.user_id', true), '');
  v_target text;
BEGIN
  IF current_user <> TG_ARGV[0] OR v_actor IS NULL OR v_role IN ('CEO', 'SYSTEM') THEN
    RETURN COALESCE(NEW, OLD);
  END IF;
  IF TG_TABLE_NAME = 'identity_user' THEN
    v_target := NEW.id::text;
    IF NEW.password IS NOT DISTINCT FROM OLD.password
       AND NEW.must_change_password IS NOT DISTINCT FROM OLD.must_change_password
       AND NEW.sensitive_locked_until IS NOT DISTINCT FROM OLD.sensitive_locked_until THEN
      RETURN NEW;
    END IF;
  ELSE
    v_target := (CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END)::text;
  END IF;
  IF v_target IS DISTINCT FROM v_actor THEN
    RAISE EXCEPTION 'ceo_only: данные входа другого пользователя (%)', TG_TABLE_NAME
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
"""


def _triggers(role):
    sql, back = [FN], []
    for table, events in (("identity_user", "UPDATE"), ("identity_totp_device", "INSERT OR UPDATE OR DELETE"),
                          ("identity_recovery_code", "INSERT OR UPDATE OR DELETE"),
                          ("identity_user_session", "UPDATE OR DELETE")):
        name = f"{table}_foreign_credentials_guard"
        sql.append(f"DROP TRIGGER IF EXISTS {name} ON {table}; CREATE TRIGGER {name} BEFORE {events} ON {table} "
                   f"FOR EACH ROW EXECUTE FUNCTION fin_foreign_credentials_guard('{role}');")
        back.append(f"DROP TRIGGER IF EXISTS {name} ON {table};")
    back.append("DROP FUNCTION IF EXISTS fin_foreign_credentials_guard();")
    return "\n".join(sql), "\n".join(back)


class Migration(migrations.Migration):
    dependencies = [("identity", "0005_user_write_guard")]
    operations = [migrations.RunSQL(*_triggers(settings.DB_APP_ROLE or "fin_app"))]

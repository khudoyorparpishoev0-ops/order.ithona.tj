"""D-40: касание и завершение сессии берут время из приложения (тот же источник, что и проверка простоя).

Прежняя функция писала `now()` базы данных, а `sessions.validate` сравнивает с `timezone.now()` приложения —
при расхождении часов сервера приложения и БД проверка простоя смещалась. Двухаргументная функция удаляется,
чтобы ни один путь не писал время БД."""
from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION fin_auth_session_mark(p_hash text, p_end_reason text, p_at timestamptz) RETURNS void
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ UPDATE identity_user_session
        SET last_seen_at = CASE WHEN p_end_reason = '' THEN p_at ELSE last_seen_at END,
            ended_at = CASE WHEN p_end_reason = '' THEN ended_at ELSE p_at END,
            end_reason = CASE WHEN p_end_reason = '' THEN end_reason ELSE left(p_end_reason, 32) END
      WHERE key_hash = p_hash AND ended_at IS NULL $$;
REVOKE ALL ON FUNCTION fin_auth_session_mark(text, text, timestamptz) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    GRANT EXECUTE ON FUNCTION fin_auth_session_mark(text, text, timestamptz) TO fin_app;
  END IF;
END $$;
DROP FUNCTION IF EXISTS fin_auth_session_mark(text, text);
"""

REVERSE = """
CREATE OR REPLACE FUNCTION fin_auth_session_mark(p_hash text, p_end_reason text) RETURNS void
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ UPDATE identity_user_session
        SET last_seen_at = CASE WHEN p_end_reason = '' THEN now() ELSE last_seen_at END,
            ended_at = CASE WHEN p_end_reason = '' THEN ended_at ELSE now() END,
            end_reason = CASE WHEN p_end_reason = '' THEN end_reason ELSE left(p_end_reason, 32) END
      WHERE key_hash = p_hash AND ended_at IS NULL $$;
REVOKE ALL ON FUNCTION fin_auth_session_mark(text, text) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    GRANT EXECUTE ON FUNCTION fin_auth_session_mark(text, text) TO fin_app;
  END IF;
END $$;
DROP FUNCTION IF EXISTS fin_auth_session_mark(text, text, timestamptz);
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0006_foreign_credentials_guard")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

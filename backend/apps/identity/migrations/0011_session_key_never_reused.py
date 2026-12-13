"""D-48: завершённую сессию нельзя «отменить» удалением строки и повторной вставкой с тем же ключом.

- У роли приложения отзывается DELETE на `identity_user_session` (приложение сессии не удаляет — только
  завершает; удаление пользователя в приложении не предусмотрено).
- Реестр завершённых ключей `identity_ended_session_key`: хеш ключа попадает в него, как только у сессии
  появляется `ended_at` (триггер AFTER INSERT/UPDATE). Вставка сессии с хешем из реестра отклоняется.
  Роль приложения может только читать и добавлять записи реестра (UPDATE/DELETE не выдаются).
Существующие завершённые сессии переносятся в реестр при миграции. Обратимо."""
from django.conf import settings
from django.db import migrations

APP = settings.DB_APP_ROLE or "fin_app"

FORWARD = f"""
CREATE TABLE IF NOT EXISTS identity_ended_session_key (
  key_hash varchar(64) PRIMARY KEY,
  ended_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO identity_ended_session_key (key_hash, ended_at)
  SELECT key_hash, ended_at FROM identity_user_session WHERE ended_at IS NOT NULL ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION fin_user_session_register_end() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.ended_at IS NOT NULL THEN
    INSERT INTO identity_ended_session_key (key_hash, ended_at) VALUES (NEW.key_hash, NEW.ended_at)
      ON CONFLICT DO NOTHING;
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS user_session_register_end ON identity_user_session;
CREATE TRIGGER user_session_register_end AFTER INSERT OR UPDATE OF ended_at ON identity_user_session
  FOR EACH ROW EXECUTE FUNCTION fin_user_session_register_end();

CREATE OR REPLACE FUNCTION fin_user_session_key_not_ended() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM identity_ended_session_key WHERE key_hash = NEW.key_hash) THEN
    RAISE EXCEPTION 'session_key_ended: ключ завершённой сессии не используется повторно'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS user_session_key_not_ended ON identity_user_session;
CREATE TRIGGER user_session_key_not_ended BEFORE INSERT OR UPDATE OF key_hash ON identity_user_session
  FOR EACH ROW EXECUTE FUNCTION fin_user_session_key_not_ended();

DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP}') THEN
    REVOKE DELETE ON identity_user_session FROM "{APP}";
    REVOKE ALL ON identity_ended_session_key FROM "{APP}";
    GRANT SELECT, INSERT ON identity_ended_session_key TO "{APP}";
  END IF;
END $$;
"""

REVERSE = f"""
DROP TRIGGER IF EXISTS user_session_key_not_ended ON identity_user_session;
DROP TRIGGER IF EXISTS user_session_register_end ON identity_user_session;
DROP FUNCTION IF EXISTS fin_user_session_key_not_ended();
DROP FUNCTION IF EXISTS fin_user_session_register_end();
DROP TABLE IF EXISTS identity_ended_session_key;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP}') THEN
    GRANT DELETE ON identity_user_session TO "{APP}";
  END IF;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0010_session_ended_is_final")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

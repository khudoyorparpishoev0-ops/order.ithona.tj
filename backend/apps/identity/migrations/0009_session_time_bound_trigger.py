"""D-44: граница времени сессии — в самой таблице, а не только в функции `fin_auth_session_mark`.

До исправления ограничение D-42 действовало лишь в функции: выход по HTTP (`sessions.end` через ORM)
записывал `ended_at` по часам приложения без границы, а роль приложения при установленном контексте компании
могла напрямую выполнить `UPDATE identity_user_session SET last_seen_at = now() + '100 days'`.

Триггер BEFORE INSERT OR UPDATE обрезает `last_seen_at` и `ended_at` до `now()` БД + допуск
(`SESSION_CLOCK_SKEW_TOLERANCE`, 120 с) — любой путь записи, любая роль. Как и в D-42, это обрезка, а не ошибка:
при расхождении часов сессия лишь раньше истекает. Внутри допуска время приложения сохраняется (D-40).
Допуск фиксируется в теле функции триггера при миграции."""
from django.conf import settings
from django.db import migrations

TOL = int(getattr(settings, "SESSION_CLOCK_SKEW_TOLERANCE", 120))

FORWARD = f"""
CREATE OR REPLACE FUNCTION fin_user_session_time_bound() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE bound timestamptz := now() + interval '{TOL} seconds';
BEGIN
  IF NEW.last_seen_at > bound THEN NEW.last_seen_at := bound; END IF;
  IF NEW.ended_at IS NOT NULL AND NEW.ended_at > bound THEN NEW.ended_at := bound; END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS user_session_time_bound ON identity_user_session;
CREATE TRIGGER user_session_time_bound BEFORE INSERT OR UPDATE OF last_seen_at, ended_at
  ON identity_user_session FOR EACH ROW EXECUTE FUNCTION fin_user_session_time_bound();
"""

REVERSE = """
DROP TRIGGER IF EXISTS user_session_time_bound ON identity_user_session;
DROP FUNCTION IF EXISTS fin_user_session_time_bound();
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0008_session_mark_bounded_time")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

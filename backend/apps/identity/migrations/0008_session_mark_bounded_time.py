"""D-42: `fin_auth_session_mark` больше не принимает произвольное время от роли приложения.

Функция выполняется с правами владельца (SECURITY DEFINER) и вызывается до установки контекста компании,
поэтому время `p_at` от приложения ограничивается в самой БД:
- не позже `now()` БД + допуск расхождения часов (`SESSION_CLOCK_SKEW_TOLERANCE`, по умолчанию 120 с):
  время из будущего обрезается до этой границы — сессию нельзя «продлить вперёд» больше чем на допуск;
  обрезка, а не ошибка: при расхождении часов сессия лишь раньше истекает (безопасный отказ), а не ломает запрос;
- не раньше уже записанного `last_seen_at`: касание не откатывает время назад (монотонность);
- время завершения (`ended_at`) тоже не может быть позже `now()` + допуск.
Внутри допуска время по-прежнему берётся из приложения — единые часы с проверкой простоя (D-40).
Допуск фиксируется в теле функции при миграции; изменение настройки требует повторного применения функции."""
from django.conf import settings
from django.db import migrations

TOL = int(getattr(settings, "SESSION_CLOCK_SKEW_TOLERANCE", 120))

FORWARD = f"""
CREATE OR REPLACE FUNCTION fin_auth_session_mark(p_hash text, p_end_reason text, p_at timestamptz) RETURNS void
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ UPDATE identity_user_session
        SET last_seen_at = CASE WHEN p_end_reason = ''
                                THEN GREATEST(last_seen_at, LEAST(p_at, now() + interval '{TOL} seconds'))
                                ELSE last_seen_at END,
            ended_at = CASE WHEN p_end_reason = '' THEN ended_at
                            ELSE LEAST(p_at, now() + interval '{TOL} seconds') END,
            end_reason = CASE WHEN p_end_reason = '' THEN end_reason ELSE left(p_end_reason, 32) END
      WHERE key_hash = p_hash AND ended_at IS NULL $$;
REVOKE ALL ON FUNCTION fin_auth_session_mark(text, text, timestamptz) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    GRANT EXECUTE ON FUNCTION fin_auth_session_mark(text, text, timestamptz) TO fin_app;
  END IF;
END $$;
"""

REVERSE = """
CREATE OR REPLACE FUNCTION fin_auth_session_mark(p_hash text, p_end_reason text, p_at timestamptz) RETURNS void
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ UPDATE identity_user_session
        SET last_seen_at = CASE WHEN p_end_reason = '' THEN p_at ELSE last_seen_at END,
            ended_at = CASE WHEN p_end_reason = '' THEN ended_at ELSE p_at END,
            end_reason = CASE WHEN p_end_reason = '' THEN end_reason ELSE left(p_end_reason, 32) END
      WHERE key_hash = p_hash AND ended_at IS NULL $$;
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0007_session_mark_app_clock")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

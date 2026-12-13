"""D-46: завершённая сессия не оживает — ни функцией, ни прямой записью роли приложения.

Расширяет триггер D-44 (`fin_user_session_time_bound`): если у строки уже есть `ended_at`, при UPDATE
значения `ended_at` и `end_reason` сохраняются прежними (попытка обнулить их молча игнорируется — как и
обрезка времени, это безопасный отказ, а не ошибка запроса). Граница времени D-44 сохраняется."""
from django.conf import settings
from django.db import migrations

TOL = int(getattr(settings, "SESSION_CLOCK_SKEW_TOLERANCE", 120))


def _fn(final: bool) -> str:
    keep = ("  IF TG_OP = 'UPDATE' AND OLD.ended_at IS NOT NULL THEN\n"
            "    NEW.ended_at := OLD.ended_at; NEW.end_reason := OLD.end_reason;\n  END IF;\n") if final else ""
    return f"""
CREATE OR REPLACE FUNCTION fin_user_session_time_bound() RETURNS trigger
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE bound timestamptz := now() + interval '{TOL} seconds';
BEGIN
{keep}  IF NEW.last_seen_at > bound THEN NEW.last_seen_at := bound; END IF;
  IF NEW.ended_at IS NOT NULL AND NEW.ended_at > bound THEN NEW.ended_at := bound; END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS user_session_time_bound ON identity_user_session;
CREATE TRIGGER user_session_time_bound BEFORE INSERT OR UPDATE OF {"last_seen_at, ended_at, end_reason" if final else "last_seen_at, ended_at"}
  ON identity_user_session FOR EACH ROW EXECUTE FUNCTION fin_user_session_time_bound();
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0009_session_time_bound_trigger")]
    operations = [migrations.RunSQL(_fn(True), _fn(False))]

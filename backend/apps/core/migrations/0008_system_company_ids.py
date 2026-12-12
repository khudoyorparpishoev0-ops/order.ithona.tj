"""Штатный обход компаний фоновыми задачами под ролью приложения.

Под fin_app строки core_company видны только своей компании (RLS). Фоновой задаче без пользователя
(регулярные платежи, загрузка курсов) нужен список компаний. Функция-определитель возвращает только
идентификаторы активных компаний и только в служебном контексте app.role = 'SYSTEM'; в контексте
пользователя (любая роль, включая CEO) — пустое множество. Названия и прочие поля не раскрываются.
"""
from django.conf import settings
from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION core_system_company_ids() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT id FROM core_company
  WHERE is_active AND current_setting('app.role', true) = 'SYSTEM'
  ORDER BY id
$$;
REVOKE ALL ON FUNCTION core_system_company_ids() FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
    EXECUTE 'GRANT EXECUTE ON FUNCTION core_system_company_ids() TO "{role}"';
  END IF;
END $$;
"""
BACKWARD = "DROP FUNCTION IF EXISTS core_system_company_ids();"


class Migration(migrations.Migration):
    dependencies = [("core", "0007_ceo_write_guards")]
    operations = [migrations.RunSQL(FORWARD.format(role=settings.DB_APP_ROLE), BACKWARD)]

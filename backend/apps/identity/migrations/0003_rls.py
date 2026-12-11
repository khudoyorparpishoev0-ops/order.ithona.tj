"""D-02: RLS для identity_user. До аутентификации пользователь ищется только через узкие
SECURITY DEFINER-функции (по точному e-mail или по идентификатору из сессии)."""
from django.db import migrations

from apps.core import rls

# Владелец таблицы (роль миграций) должен видеть все строки: под ним выполняются функции входа.
# Суперпользователь обходит RLS сам; для владельца без SUPERUSER (production) нужна явная политика.
OWNER_POLICY = """
DO $$ BEGIN
  EXECUTE 'DROP POLICY IF EXISTS owner_all ON identity_user';
  EXECUTE format('CREATE POLICY owner_all ON identity_user FOR ALL TO %I USING (true) WITH CHECK (true)',
                 current_user);
END $$;
"""

AUTH_FUNCTIONS = """
CREATE OR REPLACE FUNCTION fin_auth_user_by_email(p_email text) RETURNS SETOF identity_user
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ SELECT * FROM identity_user WHERE email = lower(p_email) LIMIT 1 $$;
CREATE OR REPLACE FUNCTION fin_auth_user_by_id(p_id uuid) RETURNS SETOF identity_user
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ SELECT * FROM identity_user WHERE id = p_id LIMIT 1 $$;
REVOKE ALL ON FUNCTION fin_auth_user_by_email(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION fin_auth_user_by_id(uuid) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    GRANT EXECUTE ON FUNCTION fin_auth_user_by_email(text) TO fin_app;
    GRANT EXECUTE ON FUNCTION fin_auth_user_by_id(uuid) TO fin_app;
  END IF;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0002_security"), ("core", "0003_db_foundation")]
    operations = [
        rls.enable_rls("identity_user"),
        migrations.RunSQL(OWNER_POLICY, "DROP POLICY IF EXISTS owner_all ON identity_user;"),
        migrations.RunSQL(
            AUTH_FUNCTIONS,
            "DROP FUNCTION IF EXISTS fin_auth_user_by_email(text); DROP FUNCTION IF EXISTS fin_auth_user_by_id(uuid);",
        ),
    ]

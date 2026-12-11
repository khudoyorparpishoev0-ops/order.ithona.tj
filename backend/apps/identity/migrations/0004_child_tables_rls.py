"""RLS для дочерних таблиц учётных записей: сессии, второй фактор, резервные коды, журнал входов.

У этих таблиц нет company_id — компания определяется через пользователя: строка видна, если её пользователь
виден по политике identity_user. До входа (контекста компании ещё нет) сессия проверяется узкими
SECURITY DEFINER-функциями по точному хешу ключа. Журнал входов: вставка разрешена всегда (в том числе
для неизвестного e-mail, без пользователя), чтение — только строк пользователей своей компании.
"""
from django.db import migrations

VISIBLE_USER = "user_id IN (SELECT id FROM identity_user)"
CHILD_TABLES = ("identity_totp_device", "identity_recovery_code", "identity_user_session")


def _owner_policy(table: str) -> str:
    return f"""
DO $$ BEGIN
  EXECUTE 'DROP POLICY IF EXISTS owner_all ON {table}';
  EXECUTE format('CREATE POLICY owner_all ON {table} FOR ALL TO %I USING (true) WITH CHECK (true)', current_user);
END $$;
"""


def _enable(table: str) -> str:
    return f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY; ALTER TABLE {table} FORCE ROW LEVEL SECURITY;"


def _disable(table: str) -> str:
    return (f"DROP POLICY IF EXISTS owner_all ON {table}; DROP POLICY IF EXISTS user_company ON {table}; "
            f"DROP POLICY IF EXISTS attempt_insert ON {table}; DROP POLICY IF EXISTS attempt_select ON {table}; "
            f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY; ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")


FORWARD = "".join(
    _enable(t) + f"DROP POLICY IF EXISTS user_company ON {t}; "
    f"CREATE POLICY user_company ON {t} USING ({VISIBLE_USER}) WITH CHECK ({VISIBLE_USER});" + _owner_policy(t)
    for t in CHILD_TABLES
) + _enable("identity_login_attempt") + f"""
DROP POLICY IF EXISTS attempt_select ON identity_login_attempt;
CREATE POLICY attempt_select ON identity_login_attempt FOR SELECT USING ({VISIBLE_USER});
DROP POLICY IF EXISTS attempt_insert ON identity_login_attempt;
CREATE POLICY attempt_insert ON identity_login_attempt FOR INSERT WITH CHECK (true);
""" + _owner_policy("identity_login_attempt") + """
CREATE OR REPLACE FUNCTION fin_auth_session_by_hash(p_hash text) RETURNS SETOF identity_user_session
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ SELECT * FROM identity_user_session WHERE key_hash = p_hash LIMIT 1 $$;
CREATE OR REPLACE FUNCTION fin_auth_session_mark(p_hash text, p_end_reason text) RETURNS void
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS
  $$ UPDATE identity_user_session
        SET last_seen_at = CASE WHEN p_end_reason = '' THEN now() ELSE last_seen_at END,
            ended_at = CASE WHEN p_end_reason = '' THEN ended_at ELSE now() END,
            end_reason = CASE WHEN p_end_reason = '' THEN end_reason ELSE left(p_end_reason, 32) END
      WHERE key_hash = p_hash AND ended_at IS NULL $$;
REVOKE ALL ON FUNCTION fin_auth_session_by_hash(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION fin_auth_session_mark(text, text) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    GRANT EXECUTE ON FUNCTION fin_auth_session_by_hash(text) TO fin_app;
    GRANT EXECUTE ON FUNCTION fin_auth_session_mark(text, text) TO fin_app;
  END IF;
END $$;
"""

REVERSE = "".join(_disable(t) for t in (*CHILD_TABLES, "identity_login_attempt")) + """
DROP FUNCTION IF EXISTS fin_auth_session_by_hash(text);
DROP FUNCTION IF EXISTS fin_auth_session_mark(text, text);
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0003_rls")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]

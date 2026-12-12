"""Второй слой: создавать учётные записи и менять роль, активность, компанию и e-mail может только CEO.

Правило проверяется триггером, а не политикой RLS: остальные поля (пароль, язык, отметки входа) пользователь
меняет у себя сам, и построчная политика их не различает. Владелец схемы (команды развёртывания,
восстановление доступа директора) не ограничивается.
"""
from django.conf import settings
from django.db import migrations

FN = r"""
CREATE OR REPLACE FUNCTION fin_user_write_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_role text := current_setting('app.role', true);
BEGIN
  IF current_user <> TG_ARGV[0] OR v_role IN ('CEO', 'SYSTEM') THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'INSERT' THEN
    RAISE EXCEPTION 'ceo_only: создание учётной записи' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.role IS DISTINCT FROM OLD.role OR NEW.is_active IS DISTINCT FROM OLD.is_active
     OR NEW.company_id IS DISTINCT FROM OLD.company_id OR NEW.email IS DISTINCT FROM OLD.email THEN
    RAISE EXCEPTION 'ceo_only: роль, активность, компания и e-mail учётной записи' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("identity", "0004_child_tables_rls")]
    operations = [
        migrations.RunSQL(
            FN + "DROP TRIGGER IF EXISTS identity_user_write_guard ON identity_user; "
            "CREATE TRIGGER identity_user_write_guard BEFORE INSERT OR UPDATE ON identity_user "
            f"FOR EACH ROW EXECUTE FUNCTION fin_user_write_guard('{settings.DB_APP_ROLE or 'fin_app'}');",
            "DROP TRIGGER IF EXISTS identity_user_write_guard ON identity_user; "
            "DROP FUNCTION IF EXISTS fin_user_write_guard();",
        ),
    ]

"""RLS: изоляция по компании; строку читает и меняет только получатель; конфиденциальное — только CEO.

Вставка разрешена любой роли компании: уведомление директору создаётся в транзакции команды сотрудника.
Прочитать или изменить чужое уведомление нельзя ни одной роли, включая директора."""
from django.db import migrations

from apps.core import rls

TABLE = "notifications_notification"
OWN = "recipient_id = NULLIF(current_setting('app.user_id', true), '')::uuid"

RECIPIENT_ONLY = f"""
DROP POLICY IF EXISTS recipient_only_select ON {TABLE};
DROP POLICY IF EXISTS recipient_only_update ON {TABLE};
DROP POLICY IF EXISTS recipient_only_delete ON {TABLE};
CREATE POLICY recipient_only_select ON {TABLE} AS RESTRICTIVE FOR SELECT USING ({OWN});
CREATE POLICY recipient_only_update ON {TABLE} AS RESTRICTIVE FOR UPDATE USING ({OWN}) WITH CHECK ({OWN});
CREATE POLICY recipient_only_delete ON {TABLE} AS RESTRICTIVE FOR DELETE USING ({OWN});
"""
RECIPIENT_ONLY_REVERSE = f"""
DROP POLICY IF EXISTS recipient_only_select ON {TABLE};
DROP POLICY IF EXISTS recipient_only_update ON {TABLE};
DROP POLICY IF EXISTS recipient_only_delete ON {TABLE};
"""

# Меняется только отметка о прочтении; содержание уведомления неизменяемо.
GUARD = f"""
CREATE OR REPLACE FUNCTION notifications_content_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.recipient_id <> OLD.recipient_id OR NEW.company_id <> OLD.company_id OR NEW.kind <> OLD.kind
     OR NEW.params <> OLD.params OR NEW.object_type <> OLD.object_type OR NEW.object_id <> OLD.object_id
     OR NEW.is_confidential <> OLD.is_confidential OR NEW.severity <> OLD.severity
     OR NEW.created_at <> OLD.created_at THEN
    RAISE EXCEPTION 'immutable_row: notification content is immutable' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS {TABLE}_guard ON {TABLE};
CREATE TRIGGER {TABLE}_guard BEFORE UPDATE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION notifications_content_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("notifications", "0001_initial"), ("core", "0003_db_foundation")]
    operations = [
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.ceo_only_policy_sql(TABLE)),
        migrations.RunSQL(RECIPIENT_ONLY, RECIPIENT_ONLY_REVERSE),
        migrations.RunSQL(GUARD, f"DROP TRIGGER IF EXISTS {TABLE}_guard ON {TABLE}; "
                                 "DROP FUNCTION IF EXISTS notifications_content_guard();"),
    ]

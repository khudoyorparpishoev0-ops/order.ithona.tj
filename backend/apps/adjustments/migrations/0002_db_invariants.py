"""RLS по компании и конфиденциальность корректировок (цель — операция с 1005/1010 и т. п.)."""
from django.db import migrations

from apps.core import rls

TABLE = "adjustments_adjustment_request"

# Проведённая или отклонённая корректировка неизменяема; удаление запрещено всегда (действует и для CEO).
GUARD = f"""
CREATE OR REPLACE FUNCTION adjustments_request_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'immutable_row: DELETE on {TABLE} is forbidden' USING ERRCODE = 'restrict_violation';
  END IF;
  IF OLD.status IN ('POSTED', 'REJECTED') THEN
    RAISE EXCEPTION 'immutable_row: decided adjustment is immutable' USING ERRCODE = 'restrict_violation';
  END IF;
  IF NEW.target_type <> OLD.target_type OR NEW.target_id <> OLD.target_id OR NEW.reason <> OLD.reason
     OR NEW.requested_by_id <> OLD.requested_by_id OR NEW.original_data <> OLD.original_data
     OR NEW.company_id <> OLD.company_id THEN
    RAISE EXCEPTION 'immutable_row: adjustment request content is immutable' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS {TABLE}_guard ON {TABLE};
CREATE TRIGGER {TABLE}_guard BEFORE UPDATE OR DELETE ON {TABLE}
  FOR EACH ROW EXECUTE FUNCTION adjustments_request_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("adjustments", "0001_initial"), ("core", "0003_db_foundation"),
                    ("treasury", "0002_db_invariants")]
    operations = [
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.ceo_only_policy_sql(TABLE)),
        migrations.RunSQL(GUARD, f"DROP TRIGGER IF EXISTS {TABLE}_guard ON {TABLE}; "
                                 "DROP FUNCTION IF EXISTS adjustments_request_guard();"),
    ]

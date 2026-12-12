from django.db import migrations

from apps.core import rls

NAME = "recurring_ceo_or_responsible"
OWN = "current_setting('app.role', true) = 'CEO' OR responsible_id::text = current_setting('app.user_id', true)"
VIA = ("current_setting('app.role', true) = 'CEO' OR EXISTS (SELECT 1 FROM recurring_schedule s "
       "WHERE s.id = schedule_id AND s.responsible_id::text = current_setting('app.user_id', true))")


def policy(table, cond):
    return (f"DROP POLICY IF EXISTS {NAME} ON {table}; "
            f"CREATE POLICY {NAME} ON {table} AS RESTRICTIVE USING ({cond}) WITH CHECK ({cond});",
            f"DROP POLICY IF EXISTS {NAME} ON {table};")


class Migration(migrations.Migration):
    dependencies = [("recurring", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        rls.enable_rls("recurring_schedule"),
        rls.enable_rls("recurring_occurrence"),
        # Не-CEO видит только графики, где он ответственный; создаёт и меняет графики только CEO.
        migrations.RunSQL(*policy("recurring_schedule", OWN)),
        migrations.RunSQL(*policy("recurring_occurrence", VIA)),
    ]

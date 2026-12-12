from django.db import migrations

from apps.core import rls

CEO_STAFF = "('CEO', 'ACCOUNTANT')"
ENGINEER = "('CEO', 'ACCOUNTANT', 'CHIEF_ENGINEER')"


def role_policy(table, roles):
    name = "payroll_roles"
    cond = f"current_setting('app.role', true) IN {roles}"
    return (f"DROP POLICY IF EXISTS {name} ON {table}; "
            f"CREATE POLICY {name} ON {table} AS RESTRICTIVE USING ({cond}) WITH CHECK ({cond});",
            f"DROP POLICY IF EXISTS {name} ON {table};")


class Migration(migrations.Migration):
    dependencies = [("payroll", "0003_corrections_import"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in ("payroll_payout_reversal", "payroll_accrual_reversal",
                                      "payroll_timesheet_import")],
        migrations.RunSQL(*rls.ceo_only_policy_sql("payroll_payout_reversal")),
        migrations.RunSQL(*rls.ceo_only_policy_sql("payroll_accrual_reversal")),
        migrations.RunSQL(*role_policy("payroll_payout_reversal", CEO_STAFF)),
        migrations.RunSQL(*role_policy("payroll_accrual_reversal", CEO_STAFF)),
        migrations.RunSQL(*role_policy("payroll_timesheet_import", ENGINEER)),
        # Отмены — такие же неизменяемые записи, как сами операции.
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_payout_reversal")),
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_accrual_reversal")),
    ]

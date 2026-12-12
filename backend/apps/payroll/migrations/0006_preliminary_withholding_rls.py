from django.db import migrations

from apps.core import rls

CEO_STAFF = "('CEO', 'ACCOUNTANT')"
SHEET_ROLES = "('CEO', 'ACCOUNTANT', 'CASHIER')"


def role_policy(table, roles):
    name = "payroll_roles"
    cond = f"current_setting('app.role', true) IN {roles}"
    return (f"DROP POLICY IF EXISTS {name} ON {table}; "
            f"CREATE POLICY {name} ON {table} AS RESTRICTIVE USING ({cond}) WITH CHECK ({cond});",
            f"DROP POLICY IF EXISTS {name} ON {table};")


class Migration(migrations.Migration):
    dependencies = [("payroll", "0005_preliminary_withholding"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in ("payroll_sheet_event", "payroll_settings", "payroll_withholding")],
        migrations.RunSQL(*rls.ceo_only_policy_sql("payroll_sheet_event")),
        migrations.RunSQL(*rls.ceo_only_policy_sql("payroll_withholding")),
        migrations.RunSQL(*role_policy("payroll_sheet_event", SHEET_ROLES)),
        migrations.RunSQL(*role_policy("payroll_withholding", CEO_STAFF)),
        migrations.RunSQL(*role_policy("payroll_settings", CEO_STAFF)),
        # Настройки зарплаты (предел удержания) пишет только CEO — второй слой в БД.
        migrations.RunSQL(*rls.ceo_write_policy_sql("payroll_settings", ("INSERT", "UPDATE", "DELETE"))),
        # История ведомости неизменяема; удержание не удаляется (меняется только статус по решению CEO).
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_sheet_event")),
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_withholding", "DELETE")),
    ]

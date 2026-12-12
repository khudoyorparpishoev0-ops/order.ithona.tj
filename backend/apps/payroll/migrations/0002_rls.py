from django.db import migrations

from apps.core import rls

CONFIDENTIAL = ["payroll_employee", "payroll_employee_rate", "payroll_sheet", "payroll_sheet_line",
                "payroll_sheet_line_project", "payroll_advance", "payroll_payout"]
TABLES = [*CONFIDENTIAL, "payroll_timesheet", "payroll_timesheet_line"]
# Ставки, ведомости и начисления — только директор и бухгалтер; выплаты видит ещё кассир (свои операции).
STAFF_ONLY = {
    "payroll_employee_rate": "('CEO', 'ACCOUNTANT')",
    "payroll_sheet_line_project": "('CEO', 'ACCOUNTANT')",
    "payroll_advance": "('CEO', 'ACCOUNTANT')",
    "payroll_sheet": "('CEO', 'ACCOUNTANT', 'CASHIER')",
    "payroll_sheet_line": "('CEO', 'ACCOUNTANT', 'CASHIER')",
    "payroll_payout": "('CEO', 'ACCOUNTANT', 'CASHIER')",
    "payroll_employee": "('CEO', 'ACCOUNTANT', 'CHIEF_ENGINEER')",
    "payroll_timesheet": "('CEO', 'ACCOUNTANT', 'CHIEF_ENGINEER')",
    "payroll_timesheet_line": "('CEO', 'ACCOUNTANT', 'CHIEF_ENGINEER')",
}


def role_policy(table, roles):
    name = "payroll_roles"
    cond = f"current_setting('app.role', true) IN {roles}"
    return (f"DROP POLICY IF EXISTS {name} ON {table}; "
            f"CREATE POLICY {name} ON {table} AS RESTRICTIVE USING ({cond}) WITH CHECK ({cond});",
            f"DROP POLICY IF EXISTS {name} ON {table};")


class Migration(migrations.Migration):
    dependencies = [("payroll", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        *[migrations.RunSQL(*rls.ceo_only_policy_sql(t)) for t in CONFIDENTIAL],
        *[migrations.RunSQL(*role_policy(t, roles)) for t, roles in STAFF_ONLY.items()],
        # История ставок, выплаты и авансы-операции неизменяемы (у аванса меняется только зачтённая сумма).
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_employee_rate")),
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_payout")),
        migrations.RunSQL(*rls.forbid_mutation_sql("payroll_advance", "DELETE")),
    ]

from django.db import migrations

from apps.core import rls

TABLES = ["loans_loan", "loans_schedule_line", "loans_operation"]


class Migration(migrations.Migration):
    dependencies = [("loans", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        # Займы видит только директор — и на уровне БД (все строки создаются с is_confidential = TRUE).
        *[migrations.RunSQL(*rls.ceo_only_policy_sql(t)) for t in TABLES],
        migrations.RunSQL(*rls.forbid_mutation_sql("loans_operation")),
    ]

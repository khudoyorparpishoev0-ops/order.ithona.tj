from django.db import migrations

from apps.core import rls

TABLE = "treasury_reconciliation_note"


class Migration(migrations.Migration):
    dependencies = [("treasury", "0003_reconciliation_note")]
    operations = [
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.ceo_only_policy_sql(TABLE)),
        migrations.RunSQL(*rls.forbid_mutation_sql(TABLE)),
    ]

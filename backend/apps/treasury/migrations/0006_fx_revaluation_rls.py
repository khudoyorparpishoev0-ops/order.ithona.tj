from django.db import migrations

from apps.core import rls

TABLE = "treasury_fx_revaluation"


class Migration(migrations.Migration):
    dependencies = [("treasury", "0005_fx_revaluation")]
    operations = [
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.ceo_only_policy_sql(TABLE)),
        migrations.RunSQL(*rls.forbid_mutation_sql(TABLE)),
    ]

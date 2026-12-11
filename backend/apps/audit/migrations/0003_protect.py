from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("audit", "0002_initial"), ("core", "0003_db_foundation")]
    operations = [
        rls.enable_rls("audit_event"),
        migrations.RunSQL(*rls.forbid_mutation_sql("audit_event")),
    ]

from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("core", "0005_fx_exchange_limits")]

    operations = [
        migrations.RunSQL(rls.TRUNCATE_FN, "DROP FUNCTION IF EXISTS fin_forbid_truncate() CASCADE;"),
    ]

from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("accountable", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [rls.enable_rls("accountable_issue"), rls.enable_rls("accountable_return")]

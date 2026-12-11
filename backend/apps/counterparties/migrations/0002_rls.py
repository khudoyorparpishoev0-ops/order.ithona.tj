from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("counterparties", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        rls.enable_rls("counterparties_customer"),
        rls.enable_rls("counterparties_supplier"),
    ]

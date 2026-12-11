from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("expenses", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        rls.enable_rls("expenses_category"),
        rls.enable_rls("expenses_required_document_rule"),
    ]

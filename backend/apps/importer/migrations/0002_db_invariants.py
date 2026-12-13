"""RLS по компании для пакетов импорта истории 2026: строки всегда конфиденциальны (видит только CEO)."""
from django.db import migrations

from apps.core import rls

TABLES = ("importer_import_batch", "importer_import_key")


class Migration(migrations.Migration):
    dependencies = [("importer", "0001_initial"), ("core", "0003_db_foundation")]
    operations = [op for t in TABLES for op in (rls.enable_rls(t), migrations.RunSQL(*rls.ceo_only_policy_sql(t)))]

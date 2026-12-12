"""Второй слой защиты записи «только CEO» (до этого правило стояло лишь в API):
курсы валют — INSERT, настройки компании — INSERT и UPDATE."""
from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("core", "0006_forbid_truncate")]
    operations = [
        migrations.RunSQL(*rls.ceo_write_policy_sql("core_fx_rate", ("INSERT",))),
        migrations.RunSQL(*rls.ceo_write_policy_sql("core_company_settings", ("INSERT", "UPDATE"))),
    ]

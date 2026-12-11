from django.db import migrations

from apps.core import rls

TABLES = ["receivables_customer_receipt", "receivables_work_acceptance", "receivables_customer_refund"]


class Migration(migrations.Migration):
    dependencies = [("receivables", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        # Поступления заказчиков и приёмки видит только директор — и на уровне БД.
        *[migrations.RunSQL(*rls.ceo_only_policy_sql(t)) for t in TABLES],
        *[migrations.RunSQL(*rls.forbid_mutation_sql(t)) for t in TABLES],
    ]

from django.db import migrations

from apps.core import rls

TABLE = "requests_operation_reversal"


class Migration(migrations.Migration):
    dependencies = [("requests", "0004_operation_reversal"), ("core", "0003_db_foundation")]

    operations = [
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.forbid_mutation_sql(TABLE)),
        # Сторно оплаты с конфиденциального счёта видит только директор.
        migrations.RunSQL(*rls.confidential_policy_sql(TABLE)),
    ]

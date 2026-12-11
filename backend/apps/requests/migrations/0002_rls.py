from django.db import migrations

from apps.core import rls

TABLES = [
    "requests_payment_request", "requests_payment_request_item", "requests_approval_event", "requests_payment",
    "requests_supplier_refund", "requests_document", "requests_document_allocation",
    "requests_expense_recognition", "requests_supplier_offset",
]
IMMUTABLE = ["requests_approval_event", "requests_payment", "requests_supplier_refund",
             "requests_expense_recognition", "requests_supplier_offset"]


class Migration(migrations.Migration):
    dependencies = [("requests", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        *[migrations.RunSQL(*rls.forbid_mutation_sql(t)) for t in IMMUTABLE],
        # Оплата с конфиденциального счёта (1005/1010): строку видит только директор на уровне БД.
        migrations.RunSQL(*rls.confidential_policy_sql("requests_payment")),
    ]

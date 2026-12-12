from django.db import migrations

from apps.core import rls

TABLE = "receivables_receipt_allocation"


def backfill(apps, schema_editor):
    """Поступления, зарегистрированные до решения №82, получают распределения из своих частей."""
    receipt_model = apps.get_model("receivables", "CustomerReceipt")
    alloc = apps.get_model("receivables", "ReceiptAllocation")
    db = schema_editor.connection.alias  # production: migrate --database owner
    for r in receipt_model.objects.using(db).all():
        if r.receivable_part > 0:
            alloc.objects.using(db).create(company_id=r.company_id, receipt_id=r.pk, contract_id=r.contract_id,
                                 project_id=r.project_id, target="RECEIVABLE", amount=r.receivable_part,
                                 amount_base=r.receivable_base)
        if r.advance_part > 0:
            alloc.objects.using(db).create(company_id=r.company_id, receipt_id=r.pk, contract_id=r.contract_id,
                                 project_id=r.project_id, target="ADVANCE", amount=r.advance_part,
                                 amount_base=r.advance_base)


class Migration(migrations.Migration):
    dependencies = [("receivables", "0003_receipt_allocation")]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        rls.enable_rls(TABLE),
        migrations.RunSQL(*rls.ceo_only_policy_sql(TABLE)),
        migrations.RunSQL(*rls.forbid_mutation_sql(TABLE)),
    ]

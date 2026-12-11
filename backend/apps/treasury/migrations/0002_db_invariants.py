"""RLS по компании и ограничительная политика конфиденциальности для казначейства."""
from django.db import migrations

from apps.core import rls

TABLES = ["treasury_money_account", "treasury_money_account_balance", "treasury_transfer", "treasury_reservation",
          "treasury_reservation_event", "treasury_cash_reconciliation", "treasury_fx_exchange"]
# Домашняя касса и «Деньги у генерального директора» для ролей, отличных от CEO, не существуют.
CONFIDENTIAL = ["treasury_money_account", "treasury_money_account_balance", "treasury_transfer",
                "treasury_cash_reconciliation", "treasury_fx_exchange"]


class Migration(migrations.Migration):
    dependencies = [("treasury", "0001_initial"), ("core", "0003_db_foundation"), ("ledger", "0002_db_invariants")]
    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        *[migrations.RunSQL(*rls.ceo_only_policy_sql(t)) for t in CONFIDENTIAL],
        # История резерва и зафиксированные сверки и обмены неизменяемы.
        migrations.RunSQL(*rls.forbid_mutation_sql("treasury_reservation_event")),
        migrations.RunSQL(*rls.forbid_mutation_sql("treasury_cash_reconciliation")),
        migrations.RunSQL(*rls.forbid_mutation_sql("treasury_fx_exchange")),
    ]

"""D-16: штатного удаления счетов, остатков, передач и резервов нет — DELETE запрещён триггером
`<таблица>_immutable`; по этому признаку core.rls.grant_app_role отзывает у роли приложения право DELETE."""
from django.db import migrations

from apps.core import rls

NO_DELETE = ["treasury_money_account", "treasury_money_account_balance", "treasury_transfer", "treasury_reservation"]


class Migration(migrations.Migration):
    dependencies = [("treasury", "0006_fx_revaluation_rls"), ("core", "0003_db_foundation")]
    operations = [migrations.RunSQL(*rls.forbid_mutation_sql(t, "DELETE")) for t in NO_DELETE]

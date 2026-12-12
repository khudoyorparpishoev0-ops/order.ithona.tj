from django.db import migrations

from apps.core import rls

TABLES = ("expenses_admin_budget", "expenses_admin_budget_line")


class Migration(migrations.Migration):
    """Административный бюджет видит и меняет только CEO: строки всегда is_confidential (CHECK),
    ограничительная политика пускает к ним только контекст CEO."""

    dependencies = [("expenses", "0003_admin_budget")]

    operations = [
        *[rls.enable_rls(t) for t in TABLES],
        *[migrations.RunSQL(*rls.ceo_only_policy_sql(t)) for t in TABLES],
    ]

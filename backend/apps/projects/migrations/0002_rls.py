from django.db import migrations

from apps.core import rls


class Migration(migrations.Migration):
    dependencies = [("projects", "0001_initial"), ("core", "0003_db_foundation")]

    operations = [
        rls.enable_rls("projects_project"),
        rls.enable_rls("projects_contract"),
        rls.enable_rls("projects_contract_amendment"),
        rls.enable_rls("projects_contract_stage"),
        rls.enable_rls("projects_budget"),
        rls.enable_rls("projects_budget_line"),
        rls.enable_rls("projects_budget_overrun_approval"),
        migrations.RunSQL(*rls.forbid_mutation_sql("projects_budget_overrun_approval")),
    ]

from django.db import migrations

from apps.core import rls

CREATE_ROLE = """
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    CREATE ROLE fin_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
EXCEPTION WHEN insufficient_privilege OR duplicate_object OR unique_violation THEN
  RAISE NOTICE 'fin_app role: skipped (%)', SQLERRM;
END $$;
"""

FORBID_FN = """
CREATE OR REPLACE FUNCTION fin_forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'immutable_row: % on % is forbidden', TG_OP, TG_TABLE_NAME
    USING ERRCODE = 'restrict_violation';
END $$;
"""


def seed_currencies(apps, schema_editor):
    Currency = apps.get_model("core", "Currency")
    db = schema_editor.connection.alias  # production: migrate --database owner; роль приложения прав записи не имеет
    for code, name, active in [("TJS", "Сомони", True), ("USD", "Доллар США", True), ("EUR", "Евро", False),
                               ("RUB", "Российский рубль", False), ("CNY", "Юань", False),
                               ("AED", "Дирхам ОАЭ", False)]:
        Currency.objects.using(db).update_or_create(code=code, defaults={"name": name, "is_active": active})


class Migration(migrations.Migration):
    dependencies = [("core", "0002_initial")]
    operations = [
        migrations.RunSQL(CREATE_ROLE, migrations.RunSQL.noop),
        migrations.RunSQL(FORBID_FN, "DROP FUNCTION IF EXISTS fin_forbid_mutation();"),
        rls.enable_rls("core_fx_rate"),
        rls.enable_rls("core_company_settings"),
        rls.enable_rls("core_sequence"),
        # Исторические курсы не изменяются задним числом.
        migrations.RunSQL(*rls.forbid_mutation_sql("core_fx_rate")),
        migrations.RunPython(seed_currencies, migrations.RunPython.noop),
    ]

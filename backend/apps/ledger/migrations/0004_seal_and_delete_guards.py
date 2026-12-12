"""Защита в глубину (AUDIT_FINDINGS D-15, D-16):

* проводка «запечатывается» после записи строк — БД отклоняет INSERT строк в запечатанную проводку;
  незапечатанная проводка не может быть зафиксирована;
* пометка REVERSED допустима только со ссылкой на сторнирующую проводку именно этой операции;
* DELETE запрещён триггером `<таблица>_immutable` на заголовке проводки, плане счетов, периодах и источнике
  остатков — по этому признаку core.rls.grant_app_role отзывает у роли приложения право DELETE.
"""
from django.db import migrations, models

from apps.core import rls

BALANCE_FN = """
CREATE OR REPLACE FUNCTION ledger_check_entry_balance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_entry uuid;
  v_debit numeric;
  v_credit numeric;
  v_count integer;
  v_foreign integer;
  v_sealed boolean;
BEGIN
  IF TG_TABLE_NAME = 'ledger_journal_entry' THEN v_entry := NEW.id; ELSE v_entry := NEW.entry_id; END IF;
  SELECT COALESCE(SUM(amount_base) FILTER (WHERE side = 'DEBIT'), 0),
         COALESCE(SUM(amount_base) FILTER (WHERE side = 'CREDIT'), 0),
         COUNT(*)
    INTO v_debit, v_credit, v_count
    FROM ledger_entry_line WHERE entry_id = v_entry;
  IF v_count < 2 THEN
    RAISE EXCEPTION 'unbalanced_entry: entry % has % line(s)', v_entry, v_count USING ERRCODE = 'check_violation';
  END IF;
  IF v_debit <> v_credit THEN
    RAISE EXCEPTION 'unbalanced_entry: entry % debit % <> credit %', v_entry, v_debit, v_credit
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT COUNT(*) INTO v_foreign FROM ledger_entry_line l JOIN ledger_journal_entry e ON e.id = l.entry_id
   WHERE l.entry_id = v_entry AND l.company_id <> e.company_id;
  IF v_foreign > 0 THEN
    RAISE EXCEPTION 'company_mismatch: entry % has lines of another company', v_entry
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT lines_sealed INTO v_sealed FROM ledger_journal_entry WHERE id = v_entry;
  IF v_sealed IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'unsealed_entry: entry % is not sealed', v_entry USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END $$;
"""

BALANCE_FN_OLD = """
CREATE OR REPLACE FUNCTION ledger_check_entry_balance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_entry uuid;
  v_debit numeric;
  v_credit numeric;
  v_count integer;
  v_foreign integer;
BEGIN
  IF TG_TABLE_NAME = 'ledger_journal_entry' THEN v_entry := NEW.id; ELSE v_entry := NEW.entry_id; END IF;
  SELECT COALESCE(SUM(amount_base) FILTER (WHERE side = 'DEBIT'), 0),
         COALESCE(SUM(amount_base) FILTER (WHERE side = 'CREDIT'), 0),
         COUNT(*)
    INTO v_debit, v_credit, v_count
    FROM ledger_entry_line WHERE entry_id = v_entry;
  IF v_count < 2 THEN
    RAISE EXCEPTION 'unbalanced_entry: entry % has % line(s)', v_entry, v_count USING ERRCODE = 'check_violation';
  END IF;
  IF v_debit <> v_credit THEN
    RAISE EXCEPTION 'unbalanced_entry: entry % debit % <> credit %', v_entry, v_debit, v_credit
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT COUNT(*) INTO v_foreign FROM ledger_entry_line l JOIN ledger_journal_entry e ON e.id = l.entry_id
   WHERE l.entry_id = v_entry AND l.company_id <> e.company_id;
  IF v_foreign > 0 THEN
    RAISE EXCEPTION 'company_mismatch: entry % has lines of another company', v_entry
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END $$;
"""

ENTRY_GUARD = """
CREATE OR REPLACE FUNCTION ledger_entry_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'immutable_row: DELETE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
  END IF;
  -- 1. «Запечатывание» после записи строк: единственное изменение — lines_sealed false -> true.
  IF NOT OLD.lines_sealed AND NEW.lines_sealed
     AND (to_jsonb(OLD) - 'lines_sealed') = (to_jsonb(NEW) - 'lines_sealed') THEN
    RETURN NEW;
  END IF;
  -- 2. POSTED -> REVERSED только со ссылкой на сторнирующую проводку именно этой операции.
  IF OLD.status = 'POSTED' AND NEW.status = 'REVERSED' AND NEW.reversed_by_id IS NOT NULL
     AND OLD.reversed_by_id IS NULL AND OLD.lines_sealed
     AND (to_jsonb(OLD) - 'status' - 'reversed_by_id') = (to_jsonb(NEW) - 'status' - 'reversed_by_id')
     AND EXISTS (SELECT 1 FROM ledger_journal_entry r
                  WHERE r.id = NEW.reversed_by_id AND r.reversal_of_id = OLD.id AND r.company_id = OLD.company_id
                    AND r.operation_type = 'REVERSAL' AND r.lines_sealed) THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'immutable_row: UPDATE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
END $$;
"""

ENTRY_GUARD_OLD = """
CREATE OR REPLACE FUNCTION ledger_entry_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'immutable_row: DELETE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
  END IF;
  IF OLD.status = 'POSTED' AND NEW.status = 'REVERSED' AND NEW.reversed_by_id IS NOT NULL
     AND OLD.reversed_by_id IS NULL
     AND (to_jsonb(OLD) - 'status' - 'reversed_by_id') = (to_jsonb(NEW) - 'status' - 'reversed_by_id') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'immutable_row: UPDATE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
END $$;
"""

LINE_SEAL = """
CREATE OR REPLACE FUNCTION ledger_line_seal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_sealed boolean;
BEGIN
  SELECT lines_sealed INTO v_sealed FROM ledger_journal_entry WHERE id = NEW.entry_id;
  -- Проводка запечатана либо не видна текущей роли: строки к ней не добавляются.
  IF v_sealed IS DISTINCT FROM false THEN
    RAISE EXCEPTION 'immutable_row: INSERT into posted entry % is forbidden', NEW.entry_id
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS ledger_entry_line_seal ON ledger_entry_line;
CREATE TRIGGER ledger_entry_line_seal BEFORE INSERT ON ledger_entry_line
  FOR EACH ROW EXECUTE FUNCTION ledger_line_seal_guard();
"""

LINE_SEAL_REV = """
DROP TRIGGER IF EXISTS ledger_entry_line_seal ON ledger_entry_line;
DROP FUNCTION IF EXISTS ledger_line_seal_guard();
"""

NO_DELETE = ["ledger_journal_entry", "ledger_account", "ledger_fiscal_period", "ledger_opening_source"]


class Migration(migrations.Migration):
    dependencies = [("ledger", "0003_opening_source_switch")]
    operations = [
        # Существующие проводки уже полны: столбец добавляется со значением true, для новых — false.
        migrations.AddField("journalentry", "lines_sealed", models.BooleanField(default=True), preserve_default=False),
        migrations.AlterField("journalentry", "lines_sealed", models.BooleanField(default=False)),
        # Значение по умолчанию на уровне БД: прямой INSERT без столбца создаёт незапечатанную проводку.
        migrations.RunSQL("ALTER TABLE ledger_journal_entry ALTER COLUMN lines_sealed SET DEFAULT false",
                          "ALTER TABLE ledger_journal_entry ALTER COLUMN lines_sealed DROP DEFAULT"),
        migrations.RunSQL(ENTRY_GUARD, ENTRY_GUARD_OLD),
        migrations.RunSQL(BALANCE_FN, BALANCE_FN_OLD),
        migrations.RunSQL(LINE_SEAL, LINE_SEAL_REV),
        *[migrations.RunSQL(*rls.forbid_mutation_sql(t, "DELETE")) for t in NO_DELETE],
    ]

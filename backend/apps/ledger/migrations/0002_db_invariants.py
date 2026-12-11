"""Инварианты главной книги на уровне БД: баланс проводки, неизменяемость, RLS, конфиденциальность."""
from django.db import migrations

from apps.core import rls

BALANCE_FN = """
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

BALANCE_TRIGGERS = """
DROP TRIGGER IF EXISTS ledger_entry_line_balance ON ledger_entry_line;
CREATE CONSTRAINT TRIGGER ledger_entry_line_balance AFTER INSERT ON ledger_entry_line
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ledger_check_entry_balance();
DROP TRIGGER IF EXISTS ledger_journal_entry_balance ON ledger_journal_entry;
CREATE CONSTRAINT TRIGGER ledger_journal_entry_balance AFTER INSERT ON ledger_journal_entry
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ledger_check_entry_balance();
"""

ENTRY_IMMUTABLE = """
CREATE OR REPLACE FUNCTION ledger_entry_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'immutable_row: DELETE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
  END IF;
  -- Единственное разрешённое изменение: POSTED -> REVERSED с указанием сторнирующей проводки.
  IF OLD.status = 'POSTED' AND NEW.status = 'REVERSED' AND NEW.reversed_by_id IS NOT NULL
     AND OLD.reversed_by_id IS NULL
     AND (to_jsonb(OLD) - 'status' - 'reversed_by_id') = (to_jsonb(NEW) - 'status' - 'reversed_by_id') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'immutable_row: UPDATE on ledger_journal_entry is forbidden' USING ERRCODE = 'restrict_violation';
END $$;
DROP TRIGGER IF EXISTS ledger_journal_entry_guard ON ledger_journal_entry;
CREATE TRIGGER ledger_journal_entry_guard BEFORE UPDATE OR DELETE ON ledger_journal_entry
  FOR EACH ROW EXECUTE FUNCTION ledger_entry_guard();
"""

ENTRY_IMMUTABLE_REV = """
DROP TRIGGER IF EXISTS ledger_journal_entry_guard ON ledger_journal_entry;
DROP FUNCTION IF EXISTS ledger_entry_guard();
"""

# Код счёта плана неизменяем и счёт неудаляем: на него ссылаются проведённые строки.
ACCOUNT_GUARD = """
CREATE OR REPLACE FUNCTION ledger_account_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' OR NEW.code <> OLD.code OR NEW.type <> OLD.type OR NEW.company_id <> OLD.company_id
     OR NEW.is_confidential <> OLD.is_confidential OR NEW.is_money <> OLD.is_money THEN
    RAISE EXCEPTION 'immutable_row: % on ledger_account is forbidden', TG_OP USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS ledger_account_guard ON ledger_account;
CREATE TRIGGER ledger_account_guard BEFORE UPDATE OR DELETE ON ledger_account
  FOR EACH ROW EXECUTE FUNCTION ledger_account_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial"), ("core", "0003_db_foundation")]
    operations = [
        migrations.RunSQL(BALANCE_FN, "DROP FUNCTION IF EXISTS ledger_check_entry_balance() CASCADE;"),
        migrations.RunSQL(
            BALANCE_TRIGGERS,
            "DROP TRIGGER IF EXISTS ledger_entry_line_balance ON ledger_entry_line; "
            "DROP TRIGGER IF EXISTS ledger_journal_entry_balance ON ledger_journal_entry;",
        ),
        migrations.RunSQL(ENTRY_IMMUTABLE, ENTRY_IMMUTABLE_REV),
        migrations.RunSQL(*rls.forbid_mutation_sql("ledger_entry_line")),
        migrations.RunSQL(
            ACCOUNT_GUARD,
            "DROP TRIGGER IF EXISTS ledger_account_guard ON ledger_account; "
            "DROP FUNCTION IF EXISTS ledger_account_guard();",
        ),
        rls.enable_rls("ledger_account"),
        rls.enable_rls("ledger_journal_entry"),
        rls.enable_rls("ledger_entry_line"),
        rls.enable_rls("ledger_fiscal_period"),
        rls.enable_rls("ledger_opening_source"),
        migrations.RunSQL(*rls.ceo_only_policy_sql("ledger_account")),
        migrations.RunSQL(*rls.ceo_only_policy_sql("ledger_journal_entry")),
        migrations.RunSQL(*rls.ceo_only_policy_sql("ledger_entry_line")),
    ]

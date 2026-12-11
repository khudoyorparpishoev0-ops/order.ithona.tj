"""RLS, конфиденциальность и неизменяемость документов на уровне БД."""
from django.db import migrations

from apps.core import rls

FILE_GUARD = """
CREATE OR REPLACE FUNCTION documents_guard_stored_file() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.is_locked THEN
      RAISE EXCEPTION 'locked_document: file % is attached to a posted operation', OLD.id
        USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN OLD;
  END IF;
  -- Содержимое файла неизменяемо всегда.
  IF NEW.sha256 <> OLD.sha256 OR NEW.storage_key <> OLD.storage_key OR NEW.size <> OLD.size
     OR NEW.company_id <> OLD.company_id THEN
    RAISE EXCEPTION 'immutable_row: stored file content cannot be changed' USING ERRCODE = 'restrict_violation';
  END IF;
  -- Закреплённый файл нельзя открепить или перепривязать.
  IF OLD.is_locked AND (NOT NEW.is_locked OR NEW.owner_type <> OLD.owner_type
     OR NEW.owner_id IS DISTINCT FROM OLD.owner_id OR NEW.document_id IS DISTINCT FROM OLD.document_id) THEN
    RAISE EXCEPTION 'locked_document: file % is attached to a posted operation', OLD.id
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS documents_stored_file_guard ON documents_stored_file;
CREATE TRIGGER documents_stored_file_guard BEFORE UPDATE OR DELETE ON documents_stored_file
  FOR EACH ROW EXECUTE FUNCTION documents_guard_stored_file();
"""

DOCUMENT_GUARD = """
CREATE OR REPLACE FUNCTION documents_guard_document() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_sum numeric;
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.verification_status = 'VERIFIED' THEN
      RAISE EXCEPTION 'immutable_row: verified document % cannot be deleted', OLD.id
        USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN OLD;
  END IF;
  IF OLD.verification_status = 'VERIFIED' AND (
       NEW.verification_status <> OLD.verification_status OR NEW.doc_type <> OLD.doc_type
       OR NEW.number <> OLD.number OR NEW.doc_date <> OLD.doc_date
       OR NEW.received_on IS DISTINCT FROM OLD.received_on OR NEW.confirms_receipt <> OLD.confirms_receipt
       OR NEW.supplier_id IS DISTINCT FROM OLD.supplier_id OR NEW.currency_id <> OLD.currency_id
       OR NEW.total_amount <> OLD.total_amount OR NEW.content_hash <> OLD.content_hash
       OR NEW.verified_by_id IS DISTINCT FROM OLD.verified_by_id
       OR NEW.verified_at IS DISTINCT FROM OLD.verified_at OR NEW.company_id <> OLD.company_id) THEN
    RAISE EXCEPTION 'immutable_row: verified document % cannot be changed', OLD.id
      USING ERRCODE = 'restrict_violation';
  END IF;
  IF NEW.total_amount <> OLD.total_amount THEN
    SELECT COALESCE(SUM(amount), 0) INTO v_sum FROM documents_document_allocation WHERE document_id = OLD.id;
    IF v_sum > NEW.total_amount THEN
      RAISE EXCEPTION 'allocation_exceeds_document: allocated % > document total %', v_sum, NEW.total_amount
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS documents_document_guard ON documents_document;
CREATE TRIGGER documents_document_guard BEFORE UPDATE OR DELETE ON documents_document
  FOR EACH ROW EXECUTE FUNCTION documents_guard_document();
"""

ALLOCATION_GUARD = """
CREATE OR REPLACE FUNCTION documents_check_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_total numeric; v_sum numeric;
BEGIN
  -- Блокировка документа сериализует одновременные распределения.
  SELECT total_amount INTO v_total FROM documents_document WHERE id = NEW.document_id FOR UPDATE;
  IF v_total IS NULL THEN
    RAISE EXCEPTION 'allocation_document_unavailable: document % is not accessible', NEW.document_id
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT COALESCE(SUM(amount), 0) INTO v_sum FROM documents_document_allocation WHERE document_id = NEW.document_id;
  IF v_sum > v_total THEN
    RAISE EXCEPTION 'allocation_exceeds_document: allocated % > document total %', v_sum, v_total
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS documents_allocation_check ON documents_document_allocation;
CREATE TRIGGER documents_allocation_check AFTER INSERT OR UPDATE ON documents_document_allocation
  FOR EACH ROW EXECUTE FUNCTION documents_check_allocation();
"""


class Migration(migrations.Migration):
    dependencies = [("documents", "0001_initial"), ("core", "0003_db_foundation")]
    operations = [
        rls.enable_rls("documents_document"),
        rls.enable_rls("documents_stored_file"),
        rls.enable_rls("documents_document_allocation"),
        rls.enable_rls("documents_download_link"),
        migrations.RunSQL(*rls.confidential_policy_sql("documents_document")),
        migrations.RunSQL(*rls.confidential_policy_sql("documents_stored_file")),
        migrations.RunSQL(
            FILE_GUARD,
            "DROP TRIGGER IF EXISTS documents_stored_file_guard ON documents_stored_file; "
            "DROP FUNCTION IF EXISTS documents_guard_stored_file();",
        ),
        migrations.RunSQL(
            DOCUMENT_GUARD,
            "DROP TRIGGER IF EXISTS documents_document_guard ON documents_document; "
            "DROP FUNCTION IF EXISTS documents_guard_document();",
        ),
        migrations.RunSQL(
            ALLOCATION_GUARD,
            "DROP TRIGGER IF EXISTS documents_allocation_check ON documents_document_allocation; "
            "DROP FUNCTION IF EXISTS documents_check_allocation();",
        ),
    ]

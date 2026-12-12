import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.audit import services as audit
from apps.audit.models import AuditEvent
from apps.core.rls import rls_context
from conftest import as_owner

pytestmark = pytest.mark.django_db


def test_chain_links_and_verifies(company, ceo):
    first = audit.record("request.approved", company_id=company.pk, actor_id=ceo.pk, actor_role="CEO",
                         object_type="payment_request", object_id="1", data={"amount": "100.00"})
    second = audit.record("request.paid", company_id=company.pk, actor_id=ceo.pk, actor_role="CEO")
    assert (first.seq, second.seq) == (1, 2)
    assert first.prev_hash == audit.GENESIS and second.prev_hash == first.hash
    assert len(first.hash) == 64
    assert audit.verify_chain(company.pk) == audit.ChainCheck(True, 2)


@pytest.mark.db_owner("пишет в цепочки чужой компании и системную")
def test_chains_are_separate_per_company(company, other_company):
    audit.record("a", company_id=company.pk)
    audit.record("b", company_id=other_company.pk)
    audit.record("system")
    assert AuditEvent.objects.filter(seq=1).count() == 3
    assert audit.verify_chain(None).checked == 1


def test_update_and_delete_are_forbidden_by_database(company):
    ev = audit.record("a", company_id=company.pk)
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.filter(pk=ev.pk).update(action="tampered")
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.filter(pk=ev.pk).delete()
    assert AuditEvent.objects.get(pk=ev.pk).action == "a"


def _tamper(sql, params):
    """Имитация вмешательства в обход приложения: суперпользователь БД отключает триггеры сессии."""
    with connection.cursor() as cur:
        cur.execute("SET LOCAL session_replication_role = replica")
        cur.execute(sql, params)
        cur.execute("SET LOCAL session_replication_role = origin")


@pytest.mark.db_owner("подделка журнала с отключением триггеров — действие владельца БД")
def test_verify_detects_changed_content(company):
    audit.record("a", company_id=company.pk, data={"amount": "100.00"})
    ev = audit.record("b", company_id=company.pk)
    audit.record("c", company_id=company.pk)
    _tamper("UPDATE audit_event SET action = 'x' WHERE id = %s", [ev.pk])
    check = audit.verify_chain(company.pk)
    assert check.ok is False and check.broken_seq == 2 and check.checked == 1


@pytest.mark.db_owner("подделка журнала с отключением триггеров — действие владельца БД")
def test_verify_detects_deleted_record(company):
    audit.record("a", company_id=company.pk)
    ev = audit.record("b", company_id=company.pk)
    audit.record("c", company_id=company.pk)
    _tamper("DELETE FROM audit_event WHERE id = %s", [ev.pk])
    check = audit.verify_chain(company.pk)
    assert check.ok is False and check.broken_seq == 3


def test_record_uses_request_context_and_rls(company, other_company, ceo):
    with as_owner():
        audit.record("foreign", company_id=other_company.pk)
    with rls_context(company.pk, ceo.pk, "CEO"):
        ev = audit.record("own")
        assert (ev.company_id, ev.actor_id, ev.actor_role) == (company.pk, ceo.pk, "CEO")
        assert list(AuditEvent.objects.values_list("action", flat=True)) == ["own"]

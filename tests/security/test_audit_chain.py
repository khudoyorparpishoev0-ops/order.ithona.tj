"""Независимая проверка журнала аудита: неизменяемость и обнаружение подмены."""

import pytest
from backend_fixtures import as_owner
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.audit import services as audit
from apps.audit.models import AuditEvent
from apps.core.rls import rls_context

TRIGGER = "audit_event_immutable"


def _fill(company, n=5):
    with rls_context(company.pk, role="CEO"):  # запись событий — в контексте своей компании, как в приложении
        return [audit.record(f"probe.{i}", company_id=company.pk, data={"i": i}) for i in range(n)]


def _verify(company):
    with rls_context(company.pk, role="CEO"):
        return audit.verify_chain(company.pk)


def _tamper(sql, params):
    """Действия злоумышленника с правами владельца БД: снять триггер, изменить, вернуть."""
    with as_owner(), connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute(f"ALTER TABLE audit_event DISABLE TRIGGER {TRIGGER}")
        cur.execute(sql, params)
        cur.execute(f"ALTER TABLE audit_event ENABLE TRIGGER {TRIGGER}")


@pytest.mark.django_db
def test_chain_is_valid_after_normal_writes(company):
    _fill(company, 7)
    res = _verify(company)
    assert res.ok and res.checked == 7


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stmt", ["UPDATE audit_event SET action = 'x' WHERE id = %s", "DELETE FROM audit_event WHERE id = %s"]
)
def test_update_delete_forbidden_for_owner(company, stmt):
    ev = _fill(company, 2)[0]
    with pytest.raises(DatabaseError, match="immutable_row"):
        with as_owner(), transaction.atomic(), connection.cursor() as cur:  # именно права владельца схемы
            cur.execute(stmt, [ev.pk])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stmt", ["UPDATE audit_event SET action = 'x' WHERE id = %s", "DELETE FROM audit_event WHERE id = %s"]
)
def test_update_delete_forbidden_for_app_role(company, stmt):
    ev = _fill(company, 2)[0]
    with pytest.raises(DatabaseError, match="immutable_row|permission denied"):
        with rls_context(company.pk, role="CEO"):
            # savepoint: иначе rls_context маскирует исходную ошибку (AUDIT_FINDINGS D-01)
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(stmt, [ev.pk])


@pytest.mark.django_db
def test_app_role_cannot_disable_trigger_or_truncate(company):
    _fill(company, 2)
    for stmt in (f"ALTER TABLE audit_event DISABLE TRIGGER {TRIGGER}", "TRUNCATE audit_event"):
        with pytest.raises(DatabaseError):
            with rls_context(company.pk, role="CEO"):
                with connection.cursor() as cur:
                    cur.execute(stmt)
    assert AuditEvent.objects.filter(company=company).count() == 2


@pytest.mark.django_db
def test_content_tampering_is_detected(company):
    evs = _fill(company, 5)
    _tamper("UPDATE audit_event SET data = '{\"i\": 100}'::jsonb WHERE id = %s", [evs[2].pk])
    res = _verify(company)
    assert not res.ok and res.broken_seq == evs[2].seq


@pytest.mark.django_db
def test_row_deletion_is_detected(company):
    evs = _fill(company, 5)
    _tamper("DELETE FROM audit_event WHERE id = %s", [evs[1].pk])
    res = _verify(company)
    assert not res.ok and res.broken_seq == evs[2].seq


@pytest.mark.django_db
def test_rehashed_single_row_is_detected_by_next_link(company):
    """Злоумышленник меняет запись и пересчитывает её собственный хеш — ломается связь следующей записи."""
    evs = _fill(company, 4)
    with as_owner():
        target = AuditEvent.objects.get(pk=evs[1].pk)
    target.action = "probe.forged"
    forged = audit.compute_hash(target)
    _tamper("UPDATE audit_event SET action = 'probe.forged', hash = %s WHERE id = %s", [forged, target.pk])
    res = _verify(company)
    assert not res.ok and res.broken_seq == evs[2].seq


@pytest.mark.django_db
def test_tail_truncation_is_not_detected_without_external_anchor(company):
    """Известное ограничение хеш-цепочки: удаление ХВОСТА не видно без внешнего якоря.

    Тест фиксирует фактическое поведение. Якорь (последний хеш во внешнем хранилище,
    SECURITY_POLICY) — задача AGENT-01; когда он появится, этот тест нужно заменить проверкой якоря.
    """
    evs = _fill(company, 4)
    _tamper("DELETE FROM audit_event WHERE id = %s", [evs[-1].pk])
    res = _verify(company)
    assert res.ok and res.checked == 3


@pytest.mark.django_db
def test_chains_of_companies_are_independent(company, other_company):
    _fill(company, 3)
    b = _fill(other_company, 3)
    _tamper("UPDATE audit_event SET action = 'x' WHERE id = %s", [b[0].pk])
    assert _verify(company).ok
    assert not _verify(other_company).ok

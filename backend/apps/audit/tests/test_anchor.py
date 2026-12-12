"""D-03: внешний якорь обнаруживает удаление хвоста журнала, которое сама цепочка не видит."""
import json

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from apps.audit import anchor
from apps.audit import services as audit
from apps.core import rls


def _events(company, n):
    with rls.rls_context(company.pk, None, "CEO"):
        for i in range(n):
            audit.record("test.event", object_type="probe", object_id=str(i))


def _as_owner(sql, params=None):
    """Действие злоумышленника с правами владельца БД: снять триггер и изменить журнал."""
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("ALTER TABLE audit_event DISABLE TRIGGER USER")
        cur.execute(sql, params)
        cur.execute("ALTER TABLE audit_event ENABLE TRIGGER USER")


@pytest.mark.db_owner("подделка журнала с отключением триггеров — действие владельца БД")
def test_anchor_detects_tail_truncation(company, other_company, tmp_path):
    _events(company, 4)
    _events(other_company, 2)
    path = tmp_path / "anchors" / "anchor.json"
    call_command("audit_anchor", "export", "--out", str(path))
    assert oct(path.stat().st_mode & 0o777) == "0o400"
    call_command("audit_anchor", "verify", "--anchor", str(path))

    _events(company, 1)  # новые записи после якоря — не нарушение
    assert anchor.verify(json.loads(path.read_text())) == []

    _as_owner("DELETE FROM audit_event WHERE company_id = %s AND seq >= 4", [company.pk])
    assert audit.verify_chain(company.pk).ok  # сама цепочка усечения не замечает
    problems = anchor.verify(json.loads(path.read_text()))
    assert len(problems) == 1 and "усечён" in problems[0]
    with pytest.raises(CommandError, match="усечён"):
        call_command("audit_anchor", "verify", "--anchor", str(path))


@pytest.mark.db_owner("подделка журнала с отключением триггеров — действие владельца БД")
def test_anchor_detects_rewritten_history_and_tampered_file(company, tmp_path):
    _events(company, 3)
    data = anchor.build()
    assert anchor.verify(data) == []

    forged = json.loads(json.dumps(data))
    forged["chains"][0]["hash"] = "0" * 64
    assert "контрольная сумма" in anchor.verify(forged)[0]

    # Владелец переписал хвост «согласованно»: удалил последнюю запись и добавил другую с тем же номером.
    _as_owner("DELETE FROM audit_event WHERE company_id = %s AND seq = 3", [company.pk])
    _events(company, 1)
    assert audit.verify_chain(company.pk).ok
    assert any("история изменена" in p for p in anchor.verify(data))


def test_anchor_export_refuses_to_overwrite(company, tmp_path):
    _events(company, 1)
    path = tmp_path / "a.json"
    call_command("audit_anchor", "export", "--out", str(path))
    with pytest.raises(CommandError, match="уже существует"):
        call_command("audit_anchor", "export", "--out", str(path))

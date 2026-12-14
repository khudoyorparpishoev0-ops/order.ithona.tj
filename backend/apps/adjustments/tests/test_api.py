"""API корректировок: права на сервере, 404 для закрытого, step-up для утверждения, суммы строками."""
import json
import uuid

import pytest

from apps.ledger.models import JournalEntry
from apps.ledger.tests.helpers import post as post_entry_helper
from apps.ledger.tests.helpers import simple_lines
from conftest import TEST_TODAY, client_for

pytestmark = pytest.mark.django_db
TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)


def post(client, url, body=None, key=True):
    headers = {"Idempotency-Key": str(uuid.uuid4()) if key is True else key} if key else {}
    return client.post(f"/api/v1/{url}", body or {}, format="json", headers=headers)


def get(client, url):
    return client.get(f"/api/v1/{url}")


@pytest.fixture
def clients(api_client_for):
    return {r: api_client_for(r) for r in ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")}


def test_adjustment_flow_and_permissions(company, ceo, users, clients, api_client_for, other_ceo):
    entry = post_entry_helper(company, users["ACCOUNTANT"], simple_lines("100.00"), entry_date=TODAY)
    body = {"target_type": "journal_entry", "target_id": str(entry.pk), "reason": "Задвоение"}
    assert post(clients["ACCOUNTANT"], "adjustments", body, key=False).status_code == 400  # нужен Idempotency-Key
    for role in ("CHIEF_ENGINEER", "REQUESTER", "CASHIER"):  # раздел не существует / чужая операция не существует
        assert post(clients[role], "adjustments", body).status_code == 404
    assert post(clients["ACCOUNTANT"], "adjustments", {**body, "reason": ""}).status_code == 400
    k = str(uuid.uuid4())
    r = post(clients["ACCOUNTANT"], "adjustments", body, key=k)
    assert r.status_code == 201 and r.json()["status"] == "REQUESTED"
    aid = r.json()["id"]
    assert post(clients["ACCOUNTANT"], "adjustments", body, key=k).json()["id"] == aid
    assert r.json()["original_data"]["lines"][0]["amount"] == "100.00"
    assert "100.0," not in json.dumps(r.json())  # суммы не уходят числами с плавающей точкой

    assert [a["id"] for a in get(clients["ACCOUNTANT"], "adjustments").json()["results"]] == [aid]
    assert get(clients["ACCOUNTANT"], f"adjustments/{aid}").status_code == 200
    assert get(clients["CASHIER"], "adjustments").json()["results"] == []
    for role in ("CHIEF_ENGINEER", "REQUESTER"):  # D-23: раздел для них не существует — 404, не пустой список
        assert get(clients[role], "adjustments").status_code == 404
    for role in ("CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        assert get(clients[role], f"adjustments/{aid}").status_code == 404
    missing = get(clients["CASHIER"], f"adjustments/{uuid.uuid4()}")
    assert missing.json() == get(clients["CASHIER"], f"adjustments/{aid}").json()  # закрытое = несуществующее
    assert get(client_for(other_ceo), f"adjustments/{aid}").status_code == 404
    assert post(client_for(other_ceo), f"adjustments/{aid}/approve").status_code == 404

    for role in ("ACCOUNTANT", "CASHIER", "REQUESTER"):
        assert post(clients[role], f"adjustments/{aid}/approve").status_code == 404
        assert post(clients[role], f"adjustments/{aid}/reject", {"reason": "x"}).status_code == 404
    stale = api_client_for("CEO", fresh_mfa=False)  # ⚑: без свежего второго фактора утверждение запрещено
    r = post(stale, f"adjustments/{aid}/approve")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_step_up_required"
    entry.refresh_from_db()
    assert entry.status == "POSTED"
    r = post(clients["CEO"], f"adjustments/{aid}/approve", {"comment": "ок"})
    assert r.status_code == 200 and r.json()["status"] == "POSTED" and r.json()["reversal_entry_id"]
    assert post(clients["CEO"], f"adjustments/{aid}/approve").json()["status"] == "POSTED"
    entry.refresh_from_db()
    assert entry.status == "REVERSED"
    assert JournalEntry.unscoped.filter(company=company, adjustment_id=aid).count() == 1
    assert post(clients["CEO"], f"adjustments/{aid}/reject", {"reason": "поздно"}).status_code == 409

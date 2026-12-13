"""AGENT-05: спецификация решений директора №82–84 (CLAUDE.md §10), написана до реализации.

Реализация AGENT-03 слита; тесты №82 проходят без изменения проверок (D-29 закрыта).
"""

from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _debt(flow, amount="4000.00"):
    flow.ok("CEO", "POST", "/work-acceptances", {"contract_id": str(flow.w["contract"].pk), "amount": amount})


def _post(flow, body, expect=None, idem=None):
    base = {"kind": "PARTIAL", "money_account_id": str(flow.w["bank"].pk)}
    return flow.call("CEO", "POST", "/customer-receipts", {**base, **body}, expect=expect, idem=idem)


def test_82_summary_shows_debt_contracts_projects_only_to_ceo(flow):
    _debt(flow)
    cust = str(flow.w["customer"].pk)
    r = flow.call("CEO", "GET", f"/customer-receipts/allocation-summary?customer_id={cust}&currency=TJS", expect=200)
    text = r.content.decode()
    assert "4000.00" in text and str(flow.w["contract"].pk) in text
    for who in NON_CEO:
        flow.call(who, "GET", f"/customer-receipts/allocation-summary?customer_id={cust}", expect=404)


def test_82_no_automatic_allocation_when_debt_is_open(flow):
    _debt(flow)
    before = flow.bal("1200")
    _post(flow, {"amount": "1000.00", "contract_id": str(flow.w["contract"].pk)}, expect=(400, 409, 422))
    assert flow.bal("1200") == before and flow.bal("2020") == 0


def test_82_partial_split_between_debt_and_advance_one_entry(flow):
    from apps.ledger.models import JournalEntry

    _debt(flow)
    n = JournalEntry.unscoped.filter(company_id=flow.company.pk).count()
    c = str(flow.w["contract"].pk)
    _post(flow, {"amount": "5000.00", "allocations": [
        {"target": "RECEIVABLE", "contract_id": c, "amount": "3000.00"},
        {"target": "ADVANCE", "contract_id": c, "amount": "2000.00"}]}, expect=201)
    assert flow.bal("1200") == D("1000.00") and flow.bal("2020") == D("-2000.00")
    assert flow.bal("4010") == D("-4000.00"), "поступление не меняет выручку"
    assert JournalEntry.unscoped.filter(company_id=flow.company.pk).count() == n + 1
    assert book_is_balanced(flow.company, expect={'CUST_PAYMENT': 1, 'OPENING_PROVISIONAL': 6, 'REVENUE_ACCEPT': 1})


def test_82_allocation_must_equal_receipt_and_not_exceed_debt(flow):
    _debt(flow)
    c = str(flow.w["contract"].pk)
    for allocs in ([{"target": "RECEIVABLE", "contract_id": c, "amount": "900.00"}],           # меньше суммы
                   [{"target": "RECEIVABLE", "contract_id": c, "amount": "1100.00"}]):         # больше суммы
        r = _post(flow, {"amount": "1000.00", "allocations": allocs}, expect=(400, 422))
        # сработала именно проверка решения №82, а не следующий уровень (несбалансированная проводка)
        assert r.json()["error"]["code"] == "allocation_sum_mismatch", r.content
    _post(flow, {"amount": "1000.00", "allocations": [                                         # отрицательная часть
        {"target": "RECEIVABLE", "contract_id": c, "amount": "-1.00"},
        {"target": "ADVANCE", "contract_id": c, "amount": "1001.00"}]}, expect=(400, 422))
    _post(flow, {"amount": "5000.00", "allocations": [{"target": "RECEIVABLE", "contract_id": c,
                                                       "amount": "5000.00"}]}, expect=(400, 409, 422))
    assert flow.bal("2020") == 0 and flow.bal("1200") == D("4000.00")


def test_82_idempotent_and_audited(flow):
    from apps.audit.models import AuditEvent

    _debt(flow)
    c = str(flow.w["contract"].pk)
    body = {"amount": "1000.00", "allocations": [{"target": "RECEIVABLE", "contract_id": c, "amount": "1000.00"}]}
    a = _post(flow, body, idem="qa-82-once")
    b = _post(flow, body, idem="qa-82-once")
    assert a.status_code == 201 and b.status_code in (200, 201) and a.json()["id"] == b.json()["id"]
    assert flow.bal("1200") == D("3000.00")
    assert AuditEvent.objects.filter(object_id=a.json()["id"]).exists()

# №83 и №84 — реальные проверки в test_decisions_83_84_attacks.py (после реализации AGENT-03).

"""AGENT-05: спецификация решений директора №82–84 (CLAUDE.md §10), написана до реализации.

Пока AGENT-03 не слил реализацию, тесты помечены strict xfail (D-29…D-31). После слияния пометки снимаются
только если тест реально проходит; сами проверки не ослабляются.
"""

from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
PENDING_82 = pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-29: решение №82 ещё не реализовано")


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _debt(flow, amount="4000.00"):
    flow.ok("CEO", "POST", "/work-acceptances", {"contract_id": str(flow.w["contract"].pk), "amount": amount})


def _post(flow, body, expect=None, idem=None):
    base = {"kind": "PARTIAL", "money_account_id": str(flow.w["bank"].pk)}
    return flow.call("CEO", "POST", "/customer-receipts", {**base, **body}, expect=expect, idem=idem)


@PENDING_82
def test_82_summary_shows_debt_contracts_projects_only_to_ceo(flow):
    _debt(flow)
    cust = str(flow.w["contract"].customer_id)
    r = flow.call("CEO", "GET", f"/customer-receipts/allocation-summary?customer_id={cust}&currency=TJS", expect=200)
    text = r.content.decode()
    assert "4000.00" in text and str(flow.w["contract"].pk) in text
    for who in NON_CEO:
        flow.call(who, "GET", f"/customer-receipts/allocation-summary?customer_id={cust}", expect=404)


@PENDING_82
def test_82_no_automatic_allocation_when_debt_is_open(flow):
    _debt(flow)
    before = flow.bal("1200")
    _post(flow, {"amount": "1000.00", "contract_id": str(flow.w["contract"].pk)}, expect=(400, 409, 422))
    assert flow.bal("1200") == before and flow.bal("2020") == 0


@PENDING_82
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
    assert book_is_balanced(flow.company)


def test_82_allocation_must_equal_receipt_and_not_exceed_debt(flow):
    _debt(flow)
    c = str(flow.w["contract"].pk)
    for allocs in ([{"target": "RECEIVABLE", "contract_id": c, "amount": "900.00"}],           # меньше суммы
                   [{"target": "RECEIVABLE", "contract_id": c, "amount": "1100.00"}],          # больше суммы
                   [{"target": "RECEIVABLE", "contract_id": c, "amount": "-1.00"},
                    {"target": "ADVANCE", "contract_id": c, "amount": "1001.00"}]):            # отрицательная часть
        _post(flow, {"amount": "1000.00", "allocations": allocs}, expect=(400, 422))
    _post(flow, {"amount": "5000.00", "allocations": [{"target": "RECEIVABLE", "contract_id": c,
                                                       "amount": "5000.00"}]}, expect=(400, 409, 422))
    assert flow.bal("2020") == 0 and flow.bal("1200") == D("4000.00")


@PENDING_82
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


@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-30: решение №83 ещё не реализовано")
def test_83_preliminary_sheet_has_no_postings_and_final_needs_accepted_timesheet(flow):
    from apps.ledger.models import JournalEntry

    r = flow.call("ACCOUNTANT", "POST", "/payroll-sheets", {"period": str(flow.w["today"].replace(day=1)),
                                                            "scope": "PRODUCTION", "preliminary": True})
    assert r.status_code == 201, r.content[:300]
    sid = r.json()["id"]
    assert r.json().get("is_preliminary") is True
    assert not JournalEntry.unscoped.filter(company_id=flow.company.pk, source_id=sid).exists()
    flow.call("CEO", "POST", f"/payroll-sheets/{sid}/approve", {}, expect=(409, 422))


@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-31: решение №84 ещё не реализовано")
def test_84_withholding_requires_ceo_basis_document_and_configured_limit(flow):
    r = flow.call("ACCOUNTANT", "POST", "/payroll-withholdings", {"amount": "10.00"})
    assert r.status_code == 404
    r = flow.call("CEO", "POST", "/payroll-withholdings", {"amount": "10.00"})
    assert r.status_code in (400, 409, 422)
    assert r.json()["error"]["code"] in ("withholding_limit_not_configured", "validation_error", "basis_required")

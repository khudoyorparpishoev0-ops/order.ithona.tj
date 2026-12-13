"""AGENT-05: независимая проверка исправлений координатора D-19, D-22, D-24, D-26 — обходные пути."""

import uuid
from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
API = "/api/v1"


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _issue(flow, rid, amount, confirm=True, expect=None):
    body = {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": amount}
    if expect is not None:
        return flow.call("CASHIER", "POST", "/accountable/issues", body, expect=expect)
    row = flow.ok("CASHIER", "POST", "/accountable/issues", body)
    if confirm:
        row = flow.ok("ACCOUNTANT", "POST", f"/accountable/issues/{row['id']}/confirm-receipt")
    return row


def _adv(flow):
    rows = flow.ok("ACCOUNTANT", "GET", "/money-accounts")["results"]
    return next(r for r in rows if r["kind"] == "ACCOUNTABLE")["id"]


def _approve_adj(flow, adj):
    return flow.ok("CEO", "POST", f"/adjustments/{adj}/approve", {"comment": "QA"})


# ------------------------------------------------------------------ D-22: выдано + оплачено ≤ утверждено

def test_d22_cash_payment_then_issue_cannot_exceed_approved(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    flow.pay(rid, "300.00")
    _issue(flow, rid, "0.01", expect=(409, 422))
    assert office - flow.account_balance("office") == D("300.00")


def test_d22_issue_in_transit_counts_before_confirmation(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    _issue(flow, rid, "300.00", confirm=False)
    flow.pay(rid, "0.01", expect=(409, 422))


def test_d22_after_partial_spend_and_return_cash_can_pay_exactly_the_rest(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    _issue(flow, rid, "300.00")
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments",
            {"source_money_account_id": _adv(flow), "amount": "100.00"})
    ret = flow.ok("ACCOUNTANT", "POST", "/accountable/returns", {"payment_request_id": rid, "amount": "200.00"})
    flow.ok("CASHIER", "POST", f"/accountable/returns/{ret['id']}/confirm-receipt")
    flow.pay(rid, "200.01", expect=(409, 422))
    flow.pay(rid, "200.00", confirm_not_duplicate=True, comment="QA: остаток")
    expected_ops = {
        'ADV_ISSUE_RECEIVE': 1,
        'ADV_ISSUE_SEND': 1,
        'ADV_RETURN_RECEIVE': 1,
        'ADV_RETURN_SEND': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_ACCOUNTABLE': 1,
        'PAY_CASHIER': 1,
    }
    assert flow.totals(rid)["paid"] == D("300.00") and book_is_balanced(flow.company, expect=expected_ops)


def test_d22_supplier_refund_into_accountable_keeps_money_with_accountant(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    _issue(flow, rid, "300.00")
    adv = _adv(flow)
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments",
            {"source_money_account_id": adv, "amount": "300.00"})
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/supplier-refunds",
            {"money_account_id": adv, "amount": "100.00"})
    # 100 вернулись бухгалтеру, а не в фонд: прямая оплата из кассы ещё 100 сверх утверждённого запрещена
    flow.pay(rid, "0.01", expect=(409, 422))


def test_d22_reversed_cash_payment_frees_room_for_issue(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    pay = flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"][0]
    adj = flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/corrections",
                  {"kind": "PAYMENT", "operation_id": pay["id"], "reason": "QA: ошибочная оплата"})["adjustment_id"]
    _approve_adj(flow, adj)
    assert flow.totals(rid)["paid"] == D("0")
    _issue(flow, rid, "300.00")
    flow.pay(rid, "0.01", expect=(409, 422))


# ------------------------------------------------------------------ D-26: резерв ≤ неоплаченная утверждённая сумма

def test_d26_reserve_tracks_unpaid_through_refunds(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    acc = str(flow.w["office"].pk)
    flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", {
        "source_money_account_id": acc, "amount": "350.00", "performed_outside_platform": True,
        "violation_reason": "QA: вне платформы"}, expect=201)
    for amount, want in (("50.00", "0.00"), ("50.00", "50.00"), ("100.00", "150.00")):
        flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds", {"money_account_id": acc,
                                                                                 "amount": amount})
        assert flow.reserved(rid) == D(want), (amount, flow.reserved(rid), flow.totals(rid))


def test_d26_reversal_of_over_limit_payment_does_not_restore_reserve(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    acc = str(flow.w["office"].pk)
    flow.pay(rid, "300.00")
    flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", {
        "source_money_account_id": acc, "amount": "50.00", "performed_outside_platform": True,
        "violation_reason": "QA: вне платформы", "confirm_not_duplicate": True, "comment": "QA"}, expect=201)
    over = next(p for p in flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"]
                if D(p["amount"]) == D("50.00"))
    adj = flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/corrections",
                  {"kind": "PAYMENT", "operation_id": over["id"], "reason": "QA: ошибочная оплата"})["adjustment_id"]
    _approve_adj(flow, adj)
    assert flow.totals(rid)["paid"] == D("300.00")
    assert flow.reserved(rid) == D("0"), flow.reserved(rid)


# ------------------------------------------------------------------ D-24: файл документа не исчезает

def test_d24_document_file_cannot_be_deleted_by_anyone(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    up = flow.upload("ACCOUNTANT")
    flow.register_doc(rid, "300.00", who="ACCOUNTANT", file_ids=[up["id"]])
    for who in ("ACCOUNTANT", "CEO", "CASHIER", "REQUESTER"):
        r = flow.client(who).delete(f"{API}/documents/files/{up['id']}")
        assert r.status_code in (404, 409), (who, r.status_code)
    assert flow.client("CEO").get(f"{API}/documents/files/{up['id']}/content").status_code == 200


def test_d24_free_upload_still_deletable_by_owner_only(flow):
    up = flow.upload("ACCOUNTANT")
    assert flow.client("REQUESTER").delete(f"{API}/documents/files/{up['id']}").status_code == 404


# ------------------------------------------------------------------ D-19: кассир не создаёт заявок

def test_d19_cashier_cannot_create_request_by_any_route(flow):
    body = {"purpose": "QA", "expense_category_id": str(flow.w["category"]["id"]), "requested_amount": "10.00"}
    assert flow.call("CASHIER", "POST", "/payment-requests", body).status_code == 404
    assert flow.call("CASHIER", "POST", "/recurring-schedules", {}).status_code == 404


def test_d19_idempotency_key_of_foreign_request_does_not_leak_it(flow):
    idem = str(uuid.uuid4())
    body = {"purpose": "QA тайна", "expense_category_id": str(flow.w["category"]["id"]), "requested_amount": "10.00"}
    flow.call("ACCOUNTANT", "POST", "/payment-requests", body, expect=201, idem=idem)
    r = flow.call("REQUESTER", "POST", "/payment-requests", body, idem=idem)
    assert r.status_code != 200 or r.json().get("initiator_id") == str(flow.users["REQUESTER"].pk), r.content[:300]
    assert b"QA \xd1\x82\xd0\xb0\xd0\xb9\xd0\xbd\xd0\xb0" not in r.content or r.status_code >= 400

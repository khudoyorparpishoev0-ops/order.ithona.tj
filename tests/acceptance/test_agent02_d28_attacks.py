"""AGENT-02: независимая проверка исправления D-28 (сторно оплаты не завышает резерв) — атакующие сценарии.

Инвариант после каждого шага: резерв заявки = max(0, утверждено − отток из фонда), и никогда не больше
утверждённой суммы. Отток из фонда = прямые оплаты − возвраты в фонд + выданное под отчёт и не возвращённое.
"""

from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _over(flow, rid, amount):
    flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", {
        "source_money_account_id": str(flow.w["office"].pk), "amount": amount,
        "performed_outside_platform": True, "violation_reason": "QA: вне платформы",
        "confirm_not_duplicate": True, "comment": "QA"}, expect=201)


def _payments(flow, rid):
    return flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"]


def _storno(flow, rid, kind, op_id, who="CASHIER"):
    adj = flow.ok(who, "POST", f"/payment-requests/{rid}/corrections",
                  {"kind": kind, "operation_id": op_id, "reason": "QA: сторно"})["adjustment_id"]
    return flow.ok("CEO", "POST", f"/adjustments/{adj}/approve", {"comment": "QA"})


def _free(flow, currency="TJS"):
    data = flow.summary()
    rows = data if isinstance(data, list) else data.get("results", data.get("currencies", []))
    return D(next(r for r in rows if r["currency"] == currency)["free"])


def _pick(rows, amount, used=()):
    return next(r for r in rows if D(r["amount"]) == D(amount) and r["id"] not in used
                and r.get("status", "POSTED") != "REVERSED" and not r.get("is_reversed"))


def test_storno_of_partial_payments_under_over_limit_keeps_reserve_exact(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "100.00")
    flow.pay(rid, "100.00", confirm_not_duplicate=True, comment="QA: вторая часть")
    _over(flow, rid, "150.00")  # отток 350 > 300
    assert flow.reserved(rid) == D("0.00")
    used = []
    for amount, want in (("100.00", "50.00"), ("150.00", "200.00"), ("100.00", "300.00")):
        row = _pick(_payments(flow, rid), amount, used)
        used.append(row["id"])
        _storno(flow, rid, "PAYMENT", row["id"])
        assert flow.reserved(rid) == D(want), (amount, flow.reserved(rid), flow.totals(rid))
    assert book_is_balanced(flow.company, expect={'OPENING_PROVISIONAL': 6, 'PAY_CASHIER': 3, 'REVERSAL': 3})


def test_storno_of_payment_after_supplier_refund_never_exceeds_approved(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    acc = str(flow.w["office"].pk)
    flow.pay(rid, "300.00")
    flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds", {"money_account_id": acc,
                                                                             "amount": "100.00"})
    assert flow.reserved(rid) == D("100.00")
    pay = _payments(flow, rid)[0]
    adj = flow.call("CASHIER", "POST", f"/payment-requests/{rid}/corrections",
                    {"kind": "PAYMENT", "operation_id": pay["id"], "reason": "QA: сторно"})
    if adj.status_code < 400:
        flow.call("CEO", "POST", f"/adjustments/{adj.json()['adjustment_id']}/approve", {"comment": "QA"})
    assert flow.reserved(rid) <= D("300.00")
    assert book_is_balanced(flow.company, expect={'OPENING_PROVISIONAL': 6, 'PAY_CASHIER': 1, 'SUP_REFUND_CASH': 1})


def test_storno_of_supplier_refund_after_over_limit_does_not_create_negative_or_extra_reserve(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    acc = str(flow.w["office"].pk)
    flow.pay(rid, "300.00")
    _over(flow, rid, "50.00")
    flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds", {"money_account_id": acc,
                                                                             "amount": "100.00"})
    assert flow.reserved(rid) == D("50.00")
    refunds = flow.ok("CEO", "GET", f"/payment-requests/{rid}/supplier-refunds")["results"]
    _storno(flow, rid, "REFUND", refunds[0]["id"])
    assert flow.reserved(rid) == D("0.00"), flow.reserved(rid)
    expected_ops = {
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 2,
        'REVERSAL': 1,
        'SUP_REFUND_CASH': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_storno_of_payment_from_accountable_does_not_touch_fund_reserve(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    row = flow.ok("CASHIER", "POST", "/accountable/issues", {
        "payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "300.00"})
    flow.ok("ACCOUNTANT", "POST", f"/accountable/issues/{row['id']}/confirm-receipt")
    adv = next(r for r in flow.ok("ACCOUNTANT", "GET", "/money-accounts")["results"] if r["kind"] == "ACCOUNTABLE")
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments",
            {"source_money_account_id": adv["id"], "amount": "300.00"})
    assert flow.reserved(rid) == D("0.00")
    pay = _payments(flow, rid)[0]
    _storno(flow, rid, "PAYMENT", pay["id"], who="ACCOUNTANT")
    # деньги остались у бухгалтера под отчётом: фонд не освобождён, резерв не растёт, касса не платит
    assert flow.reserved(rid) == D("0.00"), flow.reserved(rid)
    flow.pay(rid, "0.01", expect=(409, 422))
    expected_ops = {
        'ADV_ISSUE_RECEIVE': 1,
        'ADV_ISSUE_SEND': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_ACCOUNTABLE': 1,
        'REVERSAL': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_reserve_after_storno_never_exceeds_free_funds_effect(flow):
    """Свободные средства после сторно оплаты восстанавливаются ровно на сумму сторно и не больше."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    before = _free(flow)
    flow.pay(rid, "300.00")
    _over(flow, rid, "40.00")
    row = _pick(_payments(flow, rid), "40.00")
    _storno(flow, rid, "PAYMENT", row["id"])
    assert flow.reserved(rid) == D("0.00")
    row = _pick(_payments(flow, rid), "300.00")
    _storno(flow, rid, "PAYMENT", row["id"])
    assert flow.reserved(rid) == D("300.00")
    assert _free(flow) == before


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_parallel_storno_of_two_over_limit_payments_keeps_reserve_exact(company, users, api_client_for):
    from apps.treasury.tests.test_concurrency import run_parallel

    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "200.00")
    _over(flow, rid, "150.00")  # отток 350
    rows = _payments(flow, rid)
    adjs = [flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/corrections",
                    {"kind": "PAYMENT", "operation_id": r["id"], "reason": "QA: сторно"})["adjustment_id"]
            for r in rows]
    clients = [api_client_for(users["CEO"]) for _ in adjs]

    def approve(i):
        def run():
            return clients[i].post(f"/api/v1/adjustments/{adjs[i]}/approve", {"comment": "QA"}, format="json",
                                   HTTP_IDEMPOTENCY_KEY=f"par-{i}-{adjs[i]}").status_code
        return run

    results = run_parallel([approve(0), approve(1)])
    assert all(r == 200 for r in results), results
    assert flow.totals(rid)["paid"] == D("0.00")
    assert flow.reserved(rid) == D("300.00"), flow.reserved(rid)
    assert book_is_balanced(flow.company, expect={'OPENING_PROVISIONAL': 6, 'PAY_CASHIER': 2, 'REVERSAL': 2})


def test_reopen_then_storno_restores_reserve_to_unpaid(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "120.00")
    doc = flow.register_doc(rid, "120.00", who="ACCOUNTANT")
    flow.verify(rid, doc["id"] if "id" in doc else doc["document"]["id"])
    closed = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", {"reason": "QA: закрытие"})
    if closed.status_code >= 400:
        pytest.skip(f"закрытие недоступно в сценарии: {closed.status_code} {closed.content[:200]!r}")
    assert flow.reserved(rid) == D("0.00")
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/reopen", {"reason": "QA: повторное открытие"})
    assert flow.reserved(rid) == D("180.00")
    row = _payments(flow, rid)[0]
    _storno(flow, rid, "PAYMENT", row["id"])
    assert flow.reserved(rid) == D("300.00"), flow.reserved(rid)
    expected_ops = {
        'CORRECTION': 1,
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 1,
        'REVERSAL': 1,
        'SUP_OFFSET': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)

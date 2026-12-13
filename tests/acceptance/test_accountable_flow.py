"""Независимая приёмка подотчётных средств (ТЗ §15, §13; TEST_PLAN T-04, T-08)."""

from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _adv_account(flow, who="ACCOUNTANT"):
    rows = flow.ok(who, "GET", "/money-accounts")["results"]
    return next(r for r in rows if r["kind"] == "ACCOUNTABLE")


def _issue(flow, rid, amount, confirm=True):
    row = flow.ok("CASHIER", "POST", "/accountable/issues",
                  {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": amount})
    assert row["status"] == "SENT"
    if confirm:
        row = flow.ok("ACCOUNTANT", "POST", f"/accountable/issues/{row['id']}/confirm-receipt")
        assert row["status"] == "RECEIVED"
    return row


def _mine(flow, who="ACCOUNTANT"):
    rows = flow.ok(who, "GET", "/accountable/balances")["results"]
    mine = [r for r in rows if r["employee_id"] == str(flow.users["ACCOUNTANT"].pk)]
    return {k: D(v) for k, v in mine[0]["currencies"][0].items() if k != "currency"} if mine else None


def test_issue_is_not_expense_and_money_is_never_in_two_places(flow):
    """T-04: выдача бухгалтеру — не расход; до подтверждения деньги на 1040, после — на 1100."""
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    office = flow.account_balance("office")
    row = _issue(flow, rid, "400.00", confirm=False)
    assert flow.account_balance("office") == office - D("400.00")
    assert flow.bal("1040") == D("400.00") and flow.bal("1100") == 0
    assert D(_adv_account(flow)["balance"]) == 0  # не получено — у сотрудника ещё ничего нет
    flow.ok("ACCOUNTANT", "POST", f"/accountable/issues/{row['id']}/confirm-receipt")
    assert flow.bal("1040") == 0 and flow.bal("1100") == D("400.00")
    assert D(_adv_account(flow)["balance"]) == D("400.00")
    for code in ("5010", "5020", "6010", "1210"):
        assert flow.bal(code) == 0, f"выдача под отчёт не должна задевать {code}"
    t = flow.totals(rid)
    assert t["paid"] == 0 and t["expense_recognized"] == 0
    expected_ops = {
        'ADV_ISSUE_RECEIVE': 1,
        'ADV_ISSUE_SEND': 1,
        'OPENING_PROVISIONAL': 6,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_pay_from_accountable_refund_and_return_to_cashier(flow):
    """T-08: оплата из подотчёта, возврат поставщика обязан вернуться кассиру и не тратится на другую закупку."""
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    _issue(flow, rid, "400.00")
    adv = _adv_account(flow)["id"]
    office = flow.account_balance("office")
    body = {"source_money_account_id": adv, "amount": "350.00"}
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments", body)
    assert flow.bal("1100") == D("50.00") and flow.bal("1210", request_id=rid) == D("350.00")
    b = _mine(flow)
    assert (b["received"], b["paid"], b["balance"]) == (D("400.00"), D("350.00"), D("50.00"))

    # возврат поставщика 30 на подотчёт: должен быть сдан кассиру
    out = flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/supplier-refunds",
                  {"money_account_id": adv, "amount": "30.00"})
    assert out["refund"]["must_return_to_cash"] is True
    b = _mine(flow)
    assert b["must_return_to_cash"] == D("30.00") and b["balance"] == D("80.00")
    # ТЗ §15: возврат нельзя автоматически пустить на другую закупку — доступно только своё (50), не 80.
    resp = flow.call("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments",
                     {"source_money_account_id": adv, "amount": "80.00"})
    assert resp.status_code == 409 and "accountable_funds_unavailable" in str(resp.json())

    # сдаёт кассиру больше, чем на руках — отказ; ровно остаток — принято после подтверждения кассира
    flow.call("ACCOUNTANT", "POST", "/accountable/returns", {"payment_request_id": rid, "amount": "80.01"},
              expect=(409, 422))
    ret = flow.ok("ACCOUNTANT", "POST", "/accountable/returns", {"payment_request_id": rid, "amount": "80.00"})
    assert flow.account_balance("office") == office, "до подтверждения кассира деньги в пути, не в кассе"
    assert flow.bal("1040") == D("80.00")
    flow.call("ACCOUNTANT", "POST", f"/accountable/returns/{ret['id']}/confirm-receipt", expect=404)  # не сам себе
    flow.ok("CASHIER", "POST", f"/accountable/returns/{ret['id']}/confirm-receipt")
    assert flow.account_balance("office") == office + D("80.00")
    assert flow.bal("1100") == 0 and flow.bal("1040") == 0
    b = _mine(flow)
    assert b["balance"] == 0 and b["must_return_to_cash"] == 0
    t = flow.totals(rid)
    assert t["paid"] == D("320.00") and t["refunded"] == D("30.00")
    expected_ops = {
        'ADV_ISSUE_RECEIVE': 1,
        'ADV_ISSUE_SEND': 1,
        'ADV_RETURN_RECEIVE': 1,
        'ADV_RETURN_SEND': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_ACCOUNTABLE': 1,
        'SUP_REFUND_ACC': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_accountable_money_of_one_request_cannot_pay_another(flow):
    first = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    second = flow.approved(who="ACCOUNTANT", amount="200.00")["id"]
    _issue(flow, first, "400.00")
    adv = _adv_account(flow)["id"]
    resp = flow.call("ACCOUNTANT", "POST", f"/payment-requests/{second}/payments",
                     {"source_money_account_id": adv, "amount": "100.00"})
    assert resp.status_code == 409, resp.content
    assert flow.totals(second)["paid"] == 0 and flow.bal("1100") == D("400.00")


def test_issue_limits_and_roles(flow, users):
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    body = {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "400.01"}
    flow.call("CASHIER", "POST", "/accountable/issues", body, expect=(409, 422))  # больше утверждённого
    body["amount"] = "100.00"
    for role in ("ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        flow.call(role, "POST", "/accountable/issues", body, expect=404)
    # из банка или чужой кассы под отчёт не выдают
    flow.call("CASHIER", "POST", "/accountable/issues", {**body, "from_account_id": str(flow.w["bank"].pk)},
              expect=(404, 422))
    flow.call("CASHIER", "POST", "/accountable/issues", {**body, "from_account_id": str(flow.w["home"].pk)},
              expect=404)
    row = _issue(flow, rid, "100.00", confirm=False)
    # подтверждает только получатель
    for role in ("CASHIER", "CEO", "REQUESTER"):
        flow.call(role, "POST", f"/accountable/issues/{row['id']}/confirm-receipt", expect=404)
    # неутверждённая заявка
    draft = flow.new_request(who="ACCOUNTANT")["id"]
    flow.call("CASHIER", "POST", "/accountable/issues", {**body, "payment_request_id": draft}, expect=(404, 409, 422))


def test_issue_reduces_reservation_once_and_paying_from_accountable_does_not_reduce_again(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    assert flow.reserved(rid) == D("400.00")
    _issue(flow, rid, "300.00")
    assert flow.reserved(rid) == D("100.00")
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments",
            {"source_money_account_id": _adv_account(flow)["id"], "amount": "300.00"})
    assert flow.reserved(rid) == D("100.00")
    # выданное под отчёт + оплаченное напрямую не может превысить утверждённое
    flow.call("CASHIER", "POST", "/accountable/issues",
              {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "100.01"},
              expect=(409, 422))


def test_employee_sees_only_own_accountable_and_cashier_sees_no_spending_detail(flow, users):
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    _issue(flow, rid, "400.00")
    acc_id = str(users["ACCOUNTANT"].pk)
    assert _mine(flow, "CEO")["balance"] == D("400.00")
    for role in ("REQUESTER", "CHIEF_ENGINEER"):
        rows = flow.ok(role, "GET", "/accountable/balances")["results"]
        assert all(r["employee_id"] != acc_id for r in rows)
        flow.call(role, "GET", f"/accountable/employees/{acc_id}", expect=404)
        assert flow.ok(role, "GET", "/accountable/issues")["results"] == []
    flow.ok("ACCOUNTANT", "GET", f"/accountable/employees/{acc_id}")
    # RBAC_MATRIX §3.3/§3.5: кассир видит выданное им и возвращённое ему, без остатка и расходов сотрудника.
    assert len(flow.ok("CASHIER", "GET", "/accountable/issues")["results"]) == 1
    cashier_rows = flow.ok("CASHIER", "GET", "/accountable/balances")["results"]
    assert all(r["employee_id"] != acc_id for r in cashier_rows), "кассиру раскрыт остаток подотчёта сотрудника"
    flow.call("CASHIER", "GET", f"/accountable/employees/{acc_id}", expect=404)


def test_direct_treasury_confirmation_keeps_accountable_in_sync(flow):
    """Подтверждение передачи напрямую через API казначейства не должно оставлять выдачу «в пути»."""
    rid = flow.approved(who="ACCOUNTANT", amount="400.00")["id"]
    row = _issue(flow, rid, "400.00", confirm=False)
    transfers = flow.ok("ACCOUNTANT", "GET", "/transfers")["results"]
    tid = next(t["id"] for t in transfers if t["status"] in ("SENT", "AWAITING_CONFIRMATION"))
    flow.ok("ACCOUNTANT", "POST", f"/transfers/{tid}/confirm-receipt", {})
    issues = flow.ok("ACCOUNTANT", "GET", "/accountable/issues")["results"]
    assert next(i for i in issues if i["id"] == row["id"])["status"] == "RECEIVED"
    assert _mine(flow)["balance"] == D("400.00")


def test_issue_plus_cash_payment_cannot_exceed_approved(flow):
    """ТЗ §13: превышение утверждённой суммы требует разрешения директора. Утверждено 300: всё выдано под отчёт,
    после этого кассир не должен без разрешения оплатить из кассы ещё 300 по той же заявке."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    _issue(flow, rid, "300.00")
    resp = flow.call(
        "CASHIER", "POST", f"/payment-requests/{rid}/payments",
        {"source_money_account_id": str(flow.w["office"].pk), "amount": "300.00"})
    assert resp.status_code in (409, 422), f"оплата прошла: {resp.status_code}"
    assert office - flow.account_balance("office") == D("300.00")


def test_request_is_not_closed_while_accountable_money_is_not_returned(flow):
    """ТЗ §14: пока неиспользованный подотчётный остаток не сдан кассиру, заявка не закрывается."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    _issue(flow, rid, "300.00")
    adv = _adv_account(flow)["id"]
    flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/payments", {"source_money_account_id": adv,
                                                                       "amount": "200.00"})
    doc = flow.register_doc(rid, "200.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"])
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=(409, 422))
    assert flow.card(rid)["is_closed"] is False, resp.content
    ret = flow.ok("ACCOUNTANT", "POST", "/accountable/returns", {"payment_request_id": rid, "amount": "100.00"})
    flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=(409, 422))  # возврат ещё в пути
    flow.ok("CASHIER", "POST", f"/accountable/returns/{ret['id']}/confirm-receipt")
    assert flow.bal("1100") == 0 and flow.bal("1040") == 0
    assert flow.ok("CEO", "POST", f"/payment-requests/{rid}/close")["is_closed"] is True
    expected_ops = {
        'ADV_ISSUE_RECEIVE': 1,
        'ADV_ISSUE_SEND': 1,
        'ADV_RETURN_RECEIVE': 1,
        'ADV_RETURN_SEND': 1,
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_ACCOUNTABLE': 1,
        'SUP_OFFSET': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)

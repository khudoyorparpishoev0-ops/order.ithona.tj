"""Сверка «книга = показатели заявки» после случайных последовательностей операций (hypothesis).

Показатели карточки заявки обязаны в любой момент совпадать с сальдо главной книги по аналитике заявки:
  оплачено без проверенных документов = сальдо 1210; признано, не оплачено = −сальдо 2010;
  расход признан = оборот расходных счетов; признано = оплачено − 1210 + 2010 (решения №2, №37, TEST_PLAN T-50).
"""

import uuid
from decimal import Decimal as D

import pytest
from backend_fixtures import make_company, make_user
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from security.rbac_matrix import ROLES

from conftest import use_default_company

from .flow import Flow, book_is_balanced

AMOUNT = st.sampled_from(["0.01", "49.99", "100.00", "150.00", "300.00", "450.00"])
OPS = st.lists(
    st.tuples(st.sampled_from(["pay", "pay_outside", "doc", "doc_no_receipt", "verify", "discrepancy", "reject",
                               "refund", "more", "cancel", "close"]), st.integers(0, 1), AMOUNT),
    min_size=4, max_size=16,
)


def _check(flow, rid, expense_code, log):
    t = flow.totals(rid)
    ctx = f"{log}\nпоказатели: {t}"
    prepaid, payable = flow.bal("1210", request_id=rid), -flow.bal("2010", request_id=rid)
    assert t["paid_without_verified_documents"] == prepaid, ctx
    assert t["recognized_unpaid"] == payable, ctx
    assert t["expense_recognized"] == flow.bal(expense_code, request_id=rid), ctx
    assert t["expense_recognized"] == t["paid"] - prepaid + payable, ctx
    assert min(t["paid"], t["expense_recognized"], prepaid, payable, t["refunded"]) >= 0, ctx
    assert t["expense_recognized"] <= max(t["approved"], t["paid"]), ctx  # расход не больше утверждённого/оплаченного
    return t


def _run(flow, ops):
    office = flow.account_balance("office")
    reqs = [flow.approved(who="ACCOUNTANT", amount="300.00")["id"],
            flow.approved(who="ACCOUNTANT", amount="300.00", project=True, approve={"allow_budget_overrun": True,
                                                                                   "overrun_reason": "QA"})["id"]]
    codes, log, spent = ("6010", "5010"), [], D("0")
    acc = str(flow.w["office"].pk)
    for op, i, amount in ops:
        rid = reqs[i]
        base = f"/payment-requests/{rid}"
        docs = flow.ok("CEO", "GET", base + "/documents")["results"]
        pending = [d for d in docs if d.get("verification_status") == "PENDING_VERIFICATION"]
        if op == "pay":
            r = flow.call("CASHIER", "POST", base + "/payments", {"source_money_account_id": acc, "amount": amount,
                                                                  "confirm_not_duplicate": True,
            "comment": "QA: отдельная частичная оплата"})
            spent += D(amount) if r.status_code < 300 else 0
        elif op == "pay_outside":
            r = flow.call("CASHIER", "POST", base + "/payments", {
                "source_money_account_id": acc, "amount": amount, "confirm_not_duplicate": True,
                "performed_outside_platform": True, "violation_reason": "QA: оплачено до регистрации"})
            spent += D(amount) if r.status_code < 300 else 0
        elif op in ("doc", "doc_no_receipt"):
            extra = {} if op == "doc" else {"doc_type": "CONTRACT", "confirms_receipt": False}
            r = flow.register_doc(rid, amount, who="ACCOUNTANT", expect=tuple(range(200, 500)), **extra)
        elif op in ("verify", "discrepancy", "reject"):
            if not pending:
                continue
            path = f"{base}/documents/{pending[0]['id']}/"
            if op == "reject":
                r = flow.call("CEO", "POST", path + "reject", {"reason": "QA: не тот документ"})
            else:
                r = flow.call("CEO", "POST", path + "verify",
                              {"result": "VERIFIED" if op == "verify" else "DISCREPANCY", "comment": "QA"})
        elif op == "refund":
            r = flow.call("CASHIER", "POST", base + "/supplier-refunds", {"money_account_id": acc, "amount": amount})
            spent -= D(amount) if r.status_code < 300 else 0
        elif op == "more":
            new = str(D("300.00") + D(amount))
            r = flow.call("CEO", "POST", base + "/approve-additional",
                          {"new_amount": new, "comment": "QA", "allow_budget_overrun": True, "overrun_reason": "QA"})
        elif op == "cancel":
            r = flow.call("CEO", "POST", base + "/cancel", {"reason": "QA: отмена"})
        else:
            r = flow.call("CEO", "POST", base + "/close")
        log.append((op, i, amount, r.status_code))
        assert r.status_code < 500, f"{log}: {r.content[:400]!r}"
        for n, each in enumerate(reqs):
            _check(flow, each, codes[n], log)
        assert flow.account_balance("office") == office - spent, log
    assert book_is_balanced(flow.company)
    # занятость бюджета проектной заявки = max(утверждено, оплачено, признано);
    # отменённая/закрытая — max(оплачено, признано)
    t, card = _check(flow, reqs[1], "5010", log), flow.card(reqs[1])
    row = next(r for r in flow.ok("CEO", "GET", f"/projects/{flow.w['project'].pk}/budget-status")["items"]
               if r["budget_item"] == "MATERIALS")
    inactive = card["is_closed"] or card["approval_status"] == "CANCELLED"
    want = max(t["paid"], t["expense_recognized"]) if inactive else max(t["approved"], t["paid"],
                                                                        t["expense_recognized"])
    assert D(row["occupied"]) == want, f"{log}\n{row}\n{t}"
    # резерв не отрицателен и не больше неоплаченной утверждённой суммы
    for rid in reqs:
        tt = flow.totals(rid)
        # D-26 исправлена: резерв не превышает неоплаченную утверждённую сумму и после возврата
        assert 0 <= flow.reserved(rid) <= max(tt["approved"] - tt["paid"], D("0")), f"{log}\n{tt}"
    return log


@pytest.mark.django_db
@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=OPS)
def test_request_totals_always_equal_ledger(db, api_client_for, ops):
    company = make_company(f"ООО «Сверка-{uuid.uuid4().hex[:8]}»")
    use_default_company(company)
    users = {r: make_user(company, r) for r in ROLES}
    _run(Flow(company, users, api_client_for), ops)


@pytest.mark.django_db
def test_fixed_sequence_exercises_every_operation(company, users, api_client_for):
    """Та же сверка на заданной последовательности: каждая операция действительно выполняется (не одни отказы)."""
    ops = [("pay", 0, "100.00"), ("doc", 0, "150.00"), ("verify", 0, "0.01"), ("pay", 0, "150.00"),
           ("refund", 0, "49.99"), ("doc", 0, "49.99"), ("reject", 0, "0.01"), ("pay", 1, "300.00"),
           ("pay_outside", 1, "100.00"), ("doc", 1, "300.00"), ("discrepancy", 1, "0.01"), ("more", 1, "150.00"),
           ("doc", 1, "100.00"), ("verify", 1, "0.01"), ("doc_no_receipt", 0, "100.00"), ("verify", 0, "0.01"),
           ("close", 1, "0.01"), ("cancel", 0, "0.01")]
    log = _run(Flow(company, users, api_client_for), ops)
    done = {op for op, _, _, code in log if code < 300}
    assert {"pay", "pay_outside", "doc", "verify", "refund", "reject", "more", "discrepancy"} <= done, log

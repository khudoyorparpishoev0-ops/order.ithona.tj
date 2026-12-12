"""AGENT-05: независимый вердикт по D-28 (сторно оплаты сверх лимита завышало резерв и свободные средства).

Проверяется не конкретный сценарий исправления, а инвариант, из которого D-28 следует:
после любой последовательности оплат, возвратов поставщика и их сторно по открытой заявке
активный резерв = max(0, утверждено − отток из фонда), свободные средства = остаток фонда − резервы FUNDED,
главная книга сбалансирована, а повторное утверждение одной корректировки ничего не меняет.
"""

import random
from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
APPROVED = D("300.00")


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _acc(flow):
    return str(flow.w["office"].pk)


def _pay(flow, rid, amount):
    return flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", {
        "source_money_account_id": _acc(flow), "amount": str(amount), "performed_outside_platform": True,
        "violation_reason": "QA: вне платформы", "confirm_not_duplicate": True, "comment": "QA"}, expect=201)


def _refund(flow, rid, amount):
    return flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds",
                   {"money_account_id": _acc(flow), "amount": str(amount)})


def _storno(flow, rid, kind, op_id):
    adj = flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/corrections",
                  {"kind": kind, "operation_id": op_id, "reason": "QA: сторно"})["adjustment_id"]
    flow.ok("CEO", "POST", f"/adjustments/{adj}/approve", {"comment": "QA"})
    return adj


def _active(rows):
    return [r for r in rows if r.get("status") not in ("REVERSED", "CANCELLED") and not r.get("reversed_by_id")
            and not r.get("is_reversed")]


def _ops(flow, rid, what):
    return flow.ok("CEO", "GET", f"/payment-requests/{rid}/{what}")["results"]


def _spent(flow, rid):
    t = flow.totals(rid)
    return t["paid"]


def _free_tjs(flow):
    s = flow.summary()
    rows = s.get("results", s) if isinstance(s, dict) else s
    row = next(r for r in rows if r["currency"] == "TJS")
    return D(row["free"]), D(row["balance_on_accounts"]), D(row["reserved_funded"])


def _check(flow, rid, note):
    spent = _spent(flow, rid)
    want = max(D("0.00"), APPROVED - spent)
    assert flow.reserved(rid) == want, (note, "reserve", flow.reserved(rid), "spent", spent)
    free, total, funded = _free_tjs(flow)
    assert free == total - funded, (note, free, total, funded)
    assert funded >= flow.reserved(rid)
    assert book_is_balanced(flow.company), note


def test_d28_storno_of_in_limit_payment_after_overpayment_restores_only_unpaid(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    _pay(flow, rid, "50.00")
    first = next(p for p in _ops(flow, rid, "payments") if D(p["amount"]) == D("300.00"))
    _storno(flow, rid, "PAYMENT", first["id"])
    _check(flow, rid, "после сторно 300 при оплате 350")  # оплачено 50 → резерв 250, а не 300


def test_d28_storno_of_refund_after_partial_restore_does_not_go_negative(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    _pay(flow, rid, "350.00")
    _refund(flow, rid, "100.00")
    _check(flow, rid, "возврат 100 при оплате 350")
    ref = _ops(flow, rid, "supplier-refunds")[0]
    _storno(flow, rid, "REFUND", ref["id"])
    _check(flow, rid, "сторно возврата")


def test_d28_storno_does_not_create_free_funds_beyond_cash(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    free0, total0, _ = _free_tjs(flow)
    flow.pay(rid, "300.00")
    _pay(flow, rid, "50.00")
    over = next(p for p in _ops(flow, rid, "payments") if D(p["amount"]) == D("50.00"))
    _storno(flow, rid, "PAYMENT", over["id"])
    free, total, funded = _free_tjs(flow)
    # фонд уменьшился ровно на оставшуюся оплату 300; резерв 0 — свободные = остаток фонда
    assert total == total0 - D("300.00")
    assert free == free0, (free0, free)  # резерв 300 при утверждении уже уменьшил свободные: сторно не прибавляет
    assert free == total - funded
    _check(flow, rid, "после сторно оплаты сверх лимита")
    assert flow.reserved(rid) == D("0")


def test_d28_approving_same_adjustment_twice_changes_nothing(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    _pay(flow, rid, "50.00")
    over = next(p for p in _ops(flow, rid, "payments") if D(p["amount"]) == D("50.00"))
    adj = _storno(flow, rid, "PAYMENT", over["id"])
    before = (flow.reserved(rid), _free_tjs(flow))
    flow.call("CEO", "POST", f"/adjustments/{adj}/approve", {"comment": "QA повтор"}, expect=(200, 409))
    assert (flow.reserved(rid), _free_tjs(flow)) == before


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6])
def test_d28_random_sequences_keep_reserve_invariant(flow, seed):
    """Случайные последовательности: оплаты в лимите и сверх, возвраты, сторно оплат и возвратов."""
    rng = random.Random(seed)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    done = []
    for step in range(7):
        op = rng.choice(("pay", "pay", "refund", "storno_pay", "storno_ref"))
        spent = _spent(flow, rid)
        if op == "pay":
            _pay(flow, rid, D(rng.choice(("40.00", "120.00", "200.00"))))
        elif op == "refund" and spent > 0:
            _refund(flow, rid, min(spent, D(rng.choice(("10.00", "60.00", "150.00")))))
        elif op == "storno_pay":
            live = _active(_ops(flow, rid, "payments"))
            if live:
                _storno(flow, rid, "PAYMENT", rng.choice(live)["id"])
        elif op == "storno_ref":
            live = _active(_ops(flow, rid, "supplier-refunds"))
            if live:
                try:
                    _storno(flow, rid, "REFUND", rng.choice(live)["id"])
                except AssertionError:
                    continue  # сторно возврата может быть запрещено правилом (например, отток > оплачено)
        done.append(op)
        _check(flow, rid, f"seed={seed} step={step} ops={done}")


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_d33_random_sequences_after_close_and_reopen(flow, seed):
    """D-33: после закрытия и повторного открытия резерв по-прежнему = max(0, утверждено − отток) при любых
    последующих оплатах, возвратах и сторно (резерв повторного открытия создаётся на меньшую сумму)."""
    rng = random.Random(seed)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "120.00")
    doc = flow.register_doc(rid, "120.00", who="ACCOUNTANT")
    flow.verify(rid, doc["id"] if "id" in doc else doc["document"]["id"])
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/close", {"reason": "QA: закрытие"})
    assert flow.reserved(rid) == D("0.00")
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/reopen", {"reason": "QA: повторное открытие"})
    _check(flow, rid, "после повторного открытия")
    for step in range(6):
        op = rng.choice(("pay", "refund", "storno_pay", "storno_pay", "storno_ref"))
        spent = _spent(flow, rid)
        if op == "pay":
            _pay(flow, rid, D(rng.choice(("30.00", "90.00", "200.00"))))
        elif op == "refund" and spent > 0:
            _refund(flow, rid, min(spent, D(rng.choice(("10.00", "50.00")))))
        elif op == "storno_pay":
            live = _active(_ops(flow, rid, "payments"))
            if live:
                _storno(flow, rid, "PAYMENT", rng.choice(live)["id"])
        elif op == "storno_ref":
            live = _active(_ops(flow, rid, "supplier-refunds"))
            if live:
                try:
                    _storno(flow, rid, "REFUND", rng.choice(live)["id"])
                except AssertionError:
                    continue
        _check(flow, rid, f"seed={seed} step={step} op={op}")

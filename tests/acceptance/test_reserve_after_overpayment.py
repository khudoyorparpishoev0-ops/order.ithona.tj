"""D-26: возврат поставщика после оплаты сверх утверждённой суммы не должен восстанавливать резерв.

ТЗ §12: резерв — неоплаченная утверждённая сумма; оплачено ≥ утверждено → резерв 0 и после частичного возврата,
пока оплачено остаётся не меньше утверждённого.
"""

from decimal import Decimal as D

import pytest

from .flow import Flow


@pytest.mark.django_db
@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-26: возврат после оплаты сверх лимита завышает резерв")
def test_refund_after_over_limit_payment_does_not_restore_reserve(company, users, api_client_for):
    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    acc = str(flow.w["office"].pk)
    base = f"/payment-requests/{rid}"
    r = flow.call("CASHIER", "POST", base + "/payments", {
        "source_money_account_id": acc, "amount": "450.00", "confirm_not_duplicate": True,
        "performed_outside_platform": True, "violation_reason": "QA: оплачено до регистрации"})
    assert r.status_code == 201, r.content
    assert flow.reserved(rid) == D("0")
    r = flow.call("CASHIER", "POST", base + "/supplier-refunds", {"money_account_id": acc, "amount": "100.00"})
    assert r.status_code == 201, r.content
    t = flow.totals(rid)
    assert t["paid"] == D("350.00")
    # оплачено 350 при утверждённых 300 — резервировать нечего
    assert flow.reserved(rid) == D("0"), flow.reserved(rid)

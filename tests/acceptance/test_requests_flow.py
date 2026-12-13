"""Независимая приёмка заявок: жизненный цикл, частичные оплаты, документы, признание расхода (№37), закрытие (№7).

ТЗ §11–§14, CLAUDE.md §9.2, §10. Сценарии TEST_PLAN: T-05, T-06, T-07, T-09, T-11, T-16, T-28, T-29, T-50.
"""

import datetime as dt
from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def test_full_cycle_partial_payments_documents_recognition_close(flow):
    """T-05/T-06/T-07: 300 утверждено → оплаты 100 + 200 → документ → проверка → расход → закрытие."""
    office_before = flow.account_balance("office")
    req = flow.approved(amount="300.00")
    rid = req["id"]
    assert req["approval_status"] == "APPROVED" and req["payment_status"] == "UNPAID"
    assert flow.reserved(rid) == D("300.00")  # T-28: резерв на неоплаченную утверждённую сумму
    assert flow.account_balance("office") == office_before  # резерв не меняет остаток

    flow.pay(rid, "100.00")
    t = flow.totals(rid)
    assert (t["paid"], t["remaining_to_pay"]) == (D("100.00"), D("200.00"))
    assert flow.card(rid)["payment_status"] == "PARTIALLY_PAID"
    assert flow.reserved(rid) == D("200.00")  # оплата уменьшает резерв
    flow.pay(rid, "200.00")
    t = flow.totals(rid)
    assert t["paid"] == D("300.00") and t["paid_without_verified_documents"] == D("300.00")
    assert t["expense_recognized"] == D("0.00")
    assert flow.card(rid)["payment_status"] == "PAID"
    assert flow.account_balance("office") == office_before - D("300.00")
    # №37/§9.2: оплата без проверенного документа — аванс поставщику (1210), а не расход.
    assert flow.bal("1210", request_id=rid) == D("300.00")
    for code in ("5010", "5020", "6010", "1500"):
        assert flow.bal(code, request_id=rid) == 0, code

    doc = flow.register_doc(rid, "300.00")["document"]
    t = flow.totals(rid)
    assert t["documents_pending_verification"] == D("300.00") and t["expense_recognized"] == D("0.00")
    assert flow.bal("1210", request_id=rid) == D("300.00"), "регистрация документа не должна давать проводок"

    # T-16: закрыть до проверки документов нельзя даже директору.
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=422)
    assert "documents_pending_verification" in str(resp.json())

    flow.verify(rid, doc["id"])
    t = flow.totals(rid)
    assert t["expense_recognized"] == D("300.00")
    assert t["paid_without_verified_documents"] == D("0.00") and t["recognized_unpaid"] == D("0.00")
    assert t["documents_pending_verification"] == D("0.00")
    expense = sum(flow.bal(c, request_id=rid) for c in ("5010", "5020", "6010"))
    assert expense == D("300.00")
    assert flow.bal("1210", request_id=rid) == 0 and flow.bal("2010", request_id=rid) == 0  # зачёт 2010/1210

    closed = flow.ok("CEO", "POST", f"/payment-requests/{rid}/close")
    assert closed["is_closed"] is True and closed["document_status"] == "VERIFIED"
    assert flow.reserved(rid) == 0  # T-29
    expected_ops = {
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 2,
        'SUP_OFFSET': 1,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_partial_document_confirmation_shows_separate_figures(flow):
    """T-07: документы подтверждают часть оплаты — показатели раздельны; признано = оплачено − 1210 + 2010."""
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "250.00")
    doc = flow.register_doc(rid, "120.00")["document"]
    flow.verify(rid, doc["id"])
    t = flow.totals(rid)
    assert t["paid"] == D("250.00")
    assert t["expense_recognized"] == D("120.00")
    assert t["paid_without_verified_documents"] == D("130.00")
    assert t["recognized_unpaid"] == D("0.00")
    assert t["remaining_to_pay"] == D("50.00")
    assert t["expense_recognized"] == t["paid"] - t["paid_without_verified_documents"] + t["recognized_unpaid"]
    assert flow.bal("1210", request_id=rid) == D("130.00")
    assert flow.card(rid)["document_status"] == "PARTIAL"
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=422)
    assert "paid_without_verified_documents_outstanding" in str(resp.json())


def test_document_before_payment_gives_payable_then_offset(flow):
    """§9.2: документ без оплаты — Дт расход / Кт 2010; последующая оплата зачитывается, расход второй раз не растёт."""
    rid = flow.approved(amount="300.00")["id"]
    doc = flow.register_doc(rid, "300.00")["document"]
    flow.verify(rid, doc["id"])
    t = flow.totals(rid)
    assert t["expense_recognized"] == D("300.00") and t["recognized_unpaid"] == D("300.00") and t["paid"] == 0
    assert flow.bal("2010", request_id=rid) == D("-300.00")
    expense_before = sum(flow.bal(c, request_id=rid) for c in ("5010", "5020", "6010"))
    flow.pay(rid, "300.00")
    t = flow.totals(rid)
    assert t["recognized_unpaid"] == 0 and t["paid_without_verified_documents"] == 0
    assert flow.bal("2010", request_id=rid) == 0 and flow.bal("1210", request_id=rid) == 0
    # T-50: погашение ранее признанной задолженности не увеличивает расход повторно.
    assert sum(flow.bal(c, request_id=rid) for c in ("5010", "5020", "6010")) == expense_before == D("300.00")


def test_payment_above_approved_is_refused_and_outside_platform_is_flagged(flow):
    """T-09: превышение утверждённой суммы — отказ; фактическая оплата вне платформы регистрируется с флагом."""
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    resp = flow.pay(rid, "50.00", expect=422)
    assert resp.json().get("code", resp.json().get("error", {})) and "exceeds_approved_amount" in str(resp.json())
    assert flow.totals(rid)["paid"] == D("300.00")
    flow.pay(rid, "50.00", expect=422, performed_outside_platform=True)  # без причины — тоже отказ
    out = flow.pay(rid, "50.00", performed_outside_platform=True, violation_reason="оплачено наличными на объекте")
    assert out["payment"]["over_limit"] is True
    card = flow.card(rid)
    assert card["payment_status"] == "OVERPAID" and card["has_over_limit"] is True
    assert flow.totals(rid)["over_limit"] == D("50.00")
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=422)
    assert "over_limit_not_approved" in str(resp.json())


def test_duplicate_payment_is_suspected(flow):
    """T-11: повторная оплата той же суммы тому же поставщику требует явного подтверждения."""
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "100.00")
    resp = flow.pay(rid, "100.00", expect=409)
    assert "duplicate_suspected" in str(resp.json())
    assert flow.totals(rid)["paid"] == D("100.00")
    flow.pay(rid, "100.00", confirm_not_duplicate=True, comment="вторая партия")
    assert flow.totals(rid)["paid"] == D("200.00")


def test_same_idempotency_key_pays_once(flow):
    rid = flow.approved(amount="300.00")["id"]
    body = {"source_money_account_id": str(flow.w["office"].pk), "amount": "100.00"}
    first = flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", body, idem="same-key-1")
    second = flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments", body, idem="same-key-1")
    assert first.status_code < 300 and second.status_code < 300
    assert first.json()["payment"]["id"] == second.json()["payment"]["id"]
    assert flow.totals(rid)["paid"] == D("100.00")
    assert flow.bal("1210", request_id=rid) == D("100.00")


def test_cancel_releases_reservation_and_rejected_never_reserves(flow):
    """T-29: отмена освобождает неиспользованный резерв; отклонённая заявка резерва не создаёт."""
    rid = flow.approved(amount="300.00")["id"]
    assert flow.reserved(rid) == D("300.00")
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/cancel", {"reason": "не требуется"})
    assert flow.reserved(rid) == 0
    assert flow.card(rid)["approval_status"] == "CANCELLED"
    flow.pay(rid, "10.00", expect=(404, 409, 422))
    other = flow.new_request()["id"]
    flow.ok("CEO", "POST", f"/payment-requests/{other}/reject", {"reason": "нет"})
    assert flow.reserved(other) == 0


def test_supplier_refund_reduces_paid_and_does_not_touch_expense(flow):
    """T-08 (кассовая часть): возврат поставщика уменьшает «оплачено» и аванс 1210, расход не трогает."""
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    office = flow.account_balance("office")
    flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds",
            {"money_account_id": str(flow.w["office"].pk), "amount": "80.00"})
    t = flow.totals(rid)
    assert t["paid"] == D("220.00") and t["refunded"] == D("80.00")
    assert t["paid_without_verified_documents"] == D("220.00")
    assert flow.account_balance("office") == office + D("80.00")
    assert flow.bal("1210", request_id=rid) == D("220.00")
    # возврат больше аванса — отказ
    flow.call("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds",
              {"money_account_id": str(flow.w["office"].pk), "amount": "500.00"}, expect=(409, 422))


def test_only_ceo_decides_and_statuses_are_independent(flow, users):
    """ТЗ §10–§11: утверждает/отклоняет/возвращает только CEO; автор правит только черновик."""
    req = flow.new_request()
    rid = req["id"]
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        for cmd in ("approve", "reject", "return", "approve-additional", "assign"):
            resp = flow.call(role, "POST", f"/payment-requests/{rid}/{cmd}",
                             {"reason": "x", "comment": "x", "new_amount": "1.00",
                              "responsible_id": str(users["ACCOUNTANT"].pk)})
            assert resp.status_code in (403, 404), (role, cmd, resp.status_code)
    assert flow.card(rid)["approval_status"] == "SUBMITTED"
    flow.call("REQUESTER", "PATCH", f"/payment-requests/{rid}", {"requested_amount": "999.00"}, expect=(409,))
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/return", {"comment": "уточните модель"})
    card = flow.ok("REQUESTER", "PATCH", f"/payment-requests/{rid}", {"requested_amount": "310.00"})
    assert card["requested_amount"] == "310.00" and card["approval_status"] == "RETURNED"
    flow.ok("REQUESTER", "POST", f"/payment-requests/{rid}/submit")
    out = flow.approve(rid, approved_amount="250.00")
    assert out["approved_amount"] == "250.00" and out["requested_amount"] == "310.00"
    assert (out["approval_status"], out["payment_status"], out["document_status"]) == ("APPROVED", "UNPAID", "NONE")
    flow.call("REQUESTER", "PATCH", f"/payment-requests/{rid}", {"requested_amount": "1.00"}, expect=(409,))


def test_unapproved_request_cannot_be_paid_or_recognized(flow):
    req = flow.new_request()
    flow.pay(req["id"], "10.00", expect=(404, 409, 422))
    assert flow.bal("1210", request_id=req["id"]) == 0


# ---------------------------------------------------------------- №37 и №27: дата признания и закрытый период

def test_recognition_uses_fact_date_and_never_happens_without_verification(flow):
    from apps.ledger.models import JournalEntry
    from apps.ledger.services import business_today

    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    fact = business_today() - dt.timedelta(days=3)
    doc = flow.register_doc(rid, "300.00", received_on=str(fact))["document"]
    # расхождение — проводок нет
    flow.verify(rid, doc["id"], result="DISCREPANCY", comment="цена отличается")
    assert flow.totals(rid)["expense_recognized"] == 0
    assert flow.card(rid)["document_status"] == "DISCREPANCY"
    flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=422)
    flow.verify(rid, doc["id"])
    rec = flow.ok("CEO", "GET", f"/payment-requests/{rid}/expense-recognitions")["results"]
    assert len(rec) == 1 and rec[0]["fact_date"] == str(fact) and rec[0]["amount"] == "300.00"
    entry = JournalEntry.unscoped.get(pk=rec[0]["journal_entry_id"])
    assert entry.fact_date == fact and entry.entry_date == fact
    # повторная проверка не признаёт расход второй раз
    flow.verify(rid, doc["id"])
    assert flow.totals(rid)["expense_recognized"] == D("300.00")


def test_future_received_date_rejected(flow):
    from apps.ledger.services import business_today

    rid = flow.approved(amount="300.00")["id"]
    doc = flow.register_doc(rid, "300.00", received_on=str(business_today() + dt.timedelta(days=2)), expect=None)
    if "document" in doc:  # дата могла быть принята при регистрации — тогда проверка обязана её отклонить
        flow.verify(rid, doc["document"]["id"], expect=(409, 422))
        assert flow.totals(rid)["expense_recognized"] == 0


def test_contract_alone_does_not_recognize_expense_or_allow_close(flow):
    """ТЗ §14: договор сам по себе не доказывает оплату или получение товара."""
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", doc_type="CONTRACT", confirms_receipt=False)["document"]
    flow.verify(rid, doc["id"])
    assert flow.totals(rid)["expense_recognized"] == 0
    assert flow.bal("1210", request_id=rid) == D("300.00")
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/close", expect=422)
    assert "missing_required_documents" in str(resp.json()) or "paid_without" in str(resp.json())


def test_recognition_cannot_exceed_approved_and_paid(flow):
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "100.00")
    doc = flow.register_doc(rid, "450.00", expect=None)
    if "document" in doc:
        flow.verify(rid, doc["document"]["id"], expect=(409, 422))
    assert flow.totals(rid)["expense_recognized"] == 0


# ---------------------------------------------------------------- №7: лимит самостоятельного закрытия

def _ready_to_close(flow, who="ACCOUNTANT", amount="300.00"):
    """Заявка бухгалтера, оплаченная кассиром, с проверенным директором документом."""
    rid = flow.approved(who=who, amount=amount)["id"]
    flow.pay(rid, amount)
    doc = flow.register_doc(rid, amount, who=who)["document"]
    flow.verify(rid, doc["id"])
    return rid


def test_default_limit_zero_accountant_never_closes(flow):
    settings = flow.ok("CEO", "GET", "/settings/company")
    assert D(settings["accountant_self_close_limit"]) == 0  # решение №7: начальное значение 0
    rid = _ready_to_close(flow)
    check = flow.ok("ACCOUNTANT", "GET", f"/payment-requests/{rid}/close-check")
    assert check["blockers"] == [] and check["requires_ceo"] is True
    resp = flow.call("ACCOUNTANT", "POST", f"/payment-requests/{rid}/close", expect=422)
    assert "self_close_limit_exceeded" in str(resp.json())
    assert flow.card(rid)["is_closed"] is False
    assert flow.ok("CEO", "POST", f"/payment-requests/{rid}/close")["close_mode"] == "CEO"


def test_limit_changed_only_by_ceo_and_respected(flow):
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        flow.call(role, "GET", "/settings/company", expect=404)
        flow.call(role, "PATCH", "/settings/company", {"accountant_self_close_limit": "999999.00"}, expect=404)
    assert D(flow.ok("CEO", "GET", "/settings/company")["accountant_self_close_limit"]) == 0
    flow.ok("CEO", "PATCH", "/settings/company", {"accountant_self_close_limit": "300.00"})
    within = _ready_to_close(flow, amount="300.00")
    above = _ready_to_close(flow, amount="300.01")
    assert flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{within}/close")["close_mode"] == "ACCOUNTANT_SELF"
    resp = flow.call("ACCOUNTANT", "POST", f"/payment-requests/{above}/close", expect=422)
    assert "self_close_limit_exceeded" in str(resp.json())
    # журнал: изменение лимита фиксируется
    from apps.audit.models import AuditEvent

    assert AuditEvent.objects.filter(company_id=flow.company.pk).filter(data__icontains="300").exists() or \
        AuditEvent.objects.filter(company_id=flow.company.pk, action__icontains="settings").exists()


def test_accountant_cannot_close_over_limit_request_even_within_limit(flow):
    flow.ok("CEO", "PATCH", "/settings/company", {"accountant_self_close_limit": "10000.00"})
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    flow.pay(rid, "20.00", performed_outside_platform=True, violation_reason="доплата на месте")
    assert flow.ok("ACCOUNTANT", "GET", f"/payment-requests/{rid}")["can_self_close"] is False
    flow.call("ACCOUNTANT", "POST", f"/payment-requests/{rid}/close", expect=422)


def test_accountant_cannot_verify_documents_for_own_payments(flow):
    """Вопрос 43, строгий вариант: документы по оплатам, которые бухгалтер провёл сам, проверяет директор."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00", who="ACCOUNTANT", account="bank")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"], who="ACCOUNTANT", expect=404)
    assert flow.totals(rid)["expense_recognized"] == 0
    flow.verify(rid, doc["id"], who="CEO")
    assert flow.totals(rid)["expense_recognized"] == D("300.00")


def test_accountant_verifies_assigned_request_paid_by_cashier(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")  # платит кассир
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    out = flow.verify(rid, doc["id"], who="ACCOUNTANT")
    assert out["document"]["verification_status"] == "VERIFIED"
    assert out["document"]["verified_by"] == str(flow.users["ACCOUNTANT"].pk)
    assert flow.totals(rid)["expense_recognized"] == D("300.00")

"""Исправление операций заявки по утверждённой директором корректировке и команды повторного открытия,
дополнительного утверждения, отправки на проверку. Данные вымышленные."""
import uuid

import pytest

from apps.adjustments.models import AdjustmentRequest
from apps.adjustments.testing import approved_adjustment
from apps.audit.models import AuditEvent
from apps.core.api_errors import DomainError
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.requests import selectors, services
from apps.requests.models import ExpenseRecognition, OperationReversal, Payment, PaymentRequest
from apps.treasury.models import Reservation

from .conftest import D, add_doc, approved_request, as_user, bal, key, pay, verify

pytestmark = pytest.mark.django_db


def refresh(req):
    return PaymentRequest.unscoped.get(pk=req.pk)


def reserve(req):
    row = Reservation.unscoped.filter(payment_request_id=req.pk, status="ACTIVE").first()
    return row.amount if row else D("0.00")


def book(env, account, req):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, account, payment_request_id=req.pk).amount_base


def reverse(env, req, kind, row, reason="Ошибочная операция", adj=None):
    with as_user(env.ceo):
        adj = adj or approved_adjustment(env.company, env.ceo, target_id=row.entry_id)
        return services.reverse_operation(req.pk, kind=kind, operation_id=row.pk, adjustment_id=adj, reason=reason)


def assert_consistent(env, req):
    """Показатели заявки совпадают с книгой: сальдо 1210 и 2010 по аналитике заявки; книга сбалансирована."""
    req = refresh(req)
    assert book(env, "1210", req) == req.prepaid_base and req.prepaid_base == req.prepaid
    assert -book(env, "2010", req) in (req.payable_base, -req.payable_base) and req.payable_base == req.payable
    assert req.recognized_total == req.paid_net - req.prepaid + req.payable
    for entry in JournalEntry.unscoped.filter(company=env.company):
        lines = EntryLine.unscoped.filter(entry=entry)
        assert (sum((ln.amount_base for ln in lines if ln.side == "DEBIT"), D("0"))
                == sum((ln.amount_base for ln in lines if ln.side == "CREDIT"), D("0")))
    return req


def test_wrong_payment_is_reversed_money_returns_and_reserve_is_restored(env):
    req = approved_request(env, amount="30000.00")
    first, _, _ = pay(env, env.cashier, req, "10000.00")
    wrong, _, _ = pay(env, env.cashier, req, "12000.00")
    assert bal(env.acc.office) == D("78000.00") and reserve(req) == D("8000.00")
    saved, req = reverse(env, req, "PAYMENT", wrong)
    assert saved.kind == "PAYMENT" and saved.amount == D("12000.00") and saved.unoffset_entry is None
    assert bal(env.acc.office) == D("90000.00")          # деньги вернулись в кассу сторнирующей проводкой
    assert (req.paid_total, req.payment_status) == (D("10000.00"), "PARTIALLY_PAID")
    assert reserve(req) == D("20000.00")                 # резерв — снова на неоплаченную утверждённую сумму
    assert JournalEntry.unscoped.get(pk=wrong.entry_id).status == "REVERSED"
    assert Payment.unscoped.get(pk=wrong.pk).amount == D("12000.00")  # исходная строка не изменена
    assert_consistent(env, req)
    with as_user(env.ceo):                               # повтор — та же запись, второй проводки нет
        again, _ = services.reverse_operation(req.pk, kind="PAYMENT", operation_id=wrong.pk,
                                              adjustment_id=saved.adjustment_id, reason="повтор")
    assert again.pk == saved.pk and OperationReversal.unscoped.count() == 1
    assert JournalEntry.unscoped.filter(reversal_of_id=wrong.entry_id).count() == 1
    # верная оплата вводится обычной командой; сторнированная не считается дубликатом
    pay(env, env.cashier, req, "12000.00", comment="верная сумма", confirm_not_duplicate=True)
    assert refresh(req).paid_total == D("22000.00")
    assert first.pk != wrong.pk


def test_reversal_of_offset_payment_restores_payable_and_budget_occupancy(env):
    """Оплата уже зачтена с признанным расходом: сторно оплаты снимает зачёт, долг 2010 возвращается."""
    req = approved_request(env, amount="20000.00")
    payment, _, _ = pay(env, env.cashier, req, "20000.00")
    alloc = add_doc(env, env.accountant, req, "20000.00")
    _, req, _ = verify(env, env.ceo, req, alloc)
    assert (req.prepaid, req.payable, req.offset_total) == (D("0.00"), D("0.00"), D("20000.00"))
    saved, req = reverse(env, req, "PAYMENT", payment)
    assert saved.unoffset_amount == D("20000.00") and saved.unoffset_entry.operation_type == "CORRECTION"
    assert (req.paid_net, req.prepaid, req.payable, req.offset_total) == (
        D("0.00"), D("0.00"), D("20000.00"), D("0.00"))
    assert (req.payment_status, req.recognized_total) == ("UNPAID", D("20000.00"))
    assert book(env, "5010", req) == D("20000.00")       # расход остаётся признанным — оплата на него не влияет
    assert selectors.occupancy_base(req) == D("20000.00")
    assert_consistent(env, req)
    pay(env, env.cashier, req, "20000.00", comment="повторная оплата после сторно", confirm_not_duplicate=True)
    req = assert_consistent(env, req)
    assert (req.prepaid, req.payable, req.offset_total) == (D("0.00"), D("0.00"), D("20000.00"))


def test_recognition_reversal_returns_advance_and_frees_document(env):
    req = approved_request(env, amount="15000.00")
    pay(env, env.cashier, req, "15000.00")
    alloc = add_doc(env, env.accountant, req, "15000.00")
    _, req, _ = verify(env, env.ceo, req, alloc)
    rec = ExpenseRecognition.unscoped.get(request=req)
    assert book(env, "5010", req) == D("15000.00") and req.document_status == "VERIFIED"
    saved, req = reverse(env, req, "RECOGNITION", rec, reason="Документ относится к другой заявке")
    assert saved.kind == "RECOGNITION" and saved.unoffset_amount == D("15000.00")
    assert book(env, "5010", req) == D("0.00")           # расход снят сторно
    assert (req.recognized_total, req.prepaid, req.payable) == (D("0.00"), D("15000.00"), D("0.00"))
    assert req.document_status == "NONE"                 # документ из заявки выбыл
    assert selectors.occupancy_base(req) == D("15000.00")  # занятость бюджета: max(утверждено, оплачено, признано)
    assert_consistent(env, req)
    # сумма документа освобождена: его можно распределить на верную заявку, но не снова на эту
    other = approved_request(env, amount="15000.00")
    again = add_doc(env, env.accountant, other, "15000.00", source_document_id=alloc.document_id)
    assert again.request_id == other.pk
    with pytest.raises(DomainError) as e:
        add_doc(env, env.accountant, req, "1.00", source_document_id=alloc.document_id)
    assert e.value.status_code == 409
    # новый верный документ признаёт расход заново
    new = add_doc(env, env.accountant, req, "15000.00")
    _, req, _ = verify(env, env.ceo, req, new)
    assert req.recognized_total == D("15000.00")
    assert_consistent(env, req)


def test_supplier_refund_reversal_and_guards(env):
    req = approved_request(env, amount="10000.00")
    payment, _, _ = pay(env, env.cashier, req, "10000.00")
    with as_user(env.cashier):
        refund, _ = services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("4000.00"),
                                    idempotency_key=key())
    assert bal(env.acc.office) == D("94000.00")
    # оплату нельзя сторнировать, пока возвраты превышали бы оплаты
    with pytest.raises(DomainError) as e:
        reverse(env, req, "PAYMENT", payment)
    assert e.value.code == "refunds_exceed_payments"
    saved, req = reverse(env, req, "REFUND", refund)
    assert saved.kind == "REFUND" and bal(env.acc.office) == D("90000.00")
    assert (req.refunded_total, req.paid_net, req.prepaid, reserve(req)) == (
        D("0.00"), D("10000.00"), D("10000.00"), D("0.00"))
    assert_consistent(env, req)
    # права и состояния
    for user in (env.cashier, env.accountant, env.requester):
        with as_user(user), pytest.raises(DomainError) as e:
            services.reverse_operation(req.pk, kind="PAYMENT", operation_id=payment.pk,
                                       adjustment_id=uuid.uuid4(), reason="x")
        assert e.value.status_code == 404
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.reverse_operation(req.pk, kind="PAYMENT", operation_id=payment.pk,
                                       adjustment_id=uuid.uuid4(), reason=" ")
        assert e.value.code == "reason_required"
        with pytest.raises(Exception):  # noqa: B017, PT011 — неутверждённая корректировка отклоняется книгой
            services.reverse_operation(req.pk, kind="PAYMENT", operation_id=payment.pk,
                                       adjustment_id=uuid.uuid4(), reason="без корректировки")
    assert JournalEntry.unscoped.get(pk=payment.entry_id).status == "POSTED"
    assert refresh(req).paid_total == D("10000.00")      # отказ откатил всё


def test_closed_request_requires_reopen_by_ceo_before_correction(env):
    req = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    payment, _, _ = pay(env, env.cashier, req, "900.00")
    alloc = add_doc(env, env.accountant, req, "900.00", doc_type="CASH_RECEIPT")
    verify(env, env.ceo, req, alloc)
    with as_user(env.ceo):
        services.close(req.pk)
    with pytest.raises(DomainError) as e:
        reverse(env, req, "PAYMENT", payment)
    assert e.value.code == "request_closed"
    for user in (env.accountant, env.cashier):
        with as_user(user), pytest.raises(DomainError) as e:
            services.reopen(req.pk, "хочу открыть")
        assert e.value.status_code == 404
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.reopen(req.pk, "  ")
        assert e.value.code == "reason_required"
        req, _ = services.reopen(req.pk, "Ошибка в оплате")
        with pytest.raises(DomainError) as e:
            services.reopen(req.pk, "ещё раз")
        assert e.value.status_code == 409
    assert not req.is_closed and req.closed_at is None and req.close_mode == ""
    event = AuditEvent.objects.filter(action="request.reopened", object_id=str(req.pk)).get()
    assert event.data["reason"] == "Ошибка в оплате" and event.data["previous"]["mode"] == "CEO"
    adj = AdjustmentRequest.unscoped.get(target_id=payment.entry_id).pk  # та же утверждённая корректировка
    saved, req = reverse(env, req, "PAYMENT", payment, adj=adj)
    assert req.payment_status == "UNPAID" and reserve(req) == D("900.00")
    assert_consistent(env, req)


def test_additional_approval_request_and_decision(env):
    req = approved_request(env, amount="10000.00")
    pay(env, env.cashier, req, "10000.00")
    with as_user(env.requester), pytest.raises(DomainError) as e:
        services.request_additional_approval(req.pk, new_amount=D("12000.00"), reason="Подорожание")
    assert e.value.status_code == 404                      # чужая заявка для заявителя не существует
    with as_user(env.accountant):
        with pytest.raises(DomainError) as e:
            services.request_additional_approval(req.pk, new_amount=D("10000.00"), reason="x")
        assert e.value.code == "invalid_amount"
        with pytest.raises(DomainError) as e:
            services.request_additional_approval(req.pk, new_amount=D("12000.00"), reason="")
        assert e.value.code == "reason_required"
        req = services.request_additional_approval(req.pk, new_amount=D("12000.00"), reason="Подорожание")
    assert req.additional_requested_amount == D("12000.00") and req.approved_amount == D("10000.00")
    with pytest.raises(DomainError) as e:                 # запрос сам по себе ничего не разрешает
        pay(env, env.cashier, req, "2000.00")
    assert e.value.code == "exceeds_approved_amount"
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.decline_additional(req.pk, "нет")
    assert e.value.status_code == 404
    with as_user(env.ceo):
        req = services.decline_additional(req.pk, "Не согласовано")
    assert req.additional_requested_amount is None and req.approved_amount == D("10000.00")
    with as_user(env.accountant):
        services.request_additional_approval(req.pk, new_amount=D("12000.00"), reason="Подорожание, повторно")
    with as_user(env.ceo):
        req, _ = services.approve_additional(req.pk, new_amount=D("12000.00"), comment="Согласовано")
    assert req.approved_amount == D("12000.00") and req.additional_requested_amount is None
    pay(env, env.cashier, req, "2000.00")
    actions = set(AuditEvent.objects.filter(object_id=str(req.pk)).values_list("action", flat=True))
    assert {"request.additional_requested", "request.additional_declined", "request.approved_additional"} <= actions


def test_submit_for_verification_marks_queue_and_clears_after_check(env):
    req = approved_request(env, amount="5000.00")
    pay(env, env.cashier, req, "5000.00")
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.submit_for_verification(req.pk)
    assert e.value.code == "no_documents_to_verify"
    alloc = add_doc(env, env.accountant, req, "5000.00")
    with as_user(env.requester), pytest.raises(DomainError) as e:
        services.submit_for_verification(req.pk)
    assert e.value.status_code == 404
    with as_user(env.accountant):
        req = services.submit_for_verification(req.pk)
        assert services.submit_for_verification(req.pk).verification_requested_at == req.verification_requested_at
    assert req.verification_requested_at is not None
    _, req, _ = verify(env, env.ceo, req, alloc)
    assert req.verification_requested_at is None          # очередь проверки пуста — отметка снята


def test_new_commands_via_api(env, api_client_for):
    req = approved_request(env, amount="7000.00")
    pay(env, env.cashier, req, "7000.00")
    head = lambda: {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}  # noqa: E731
    url = f"/api/v1/payment-requests/{req.pk}"
    accountant, ceo, requester = api_client_for("ACCOUNTANT"), api_client_for("CEO"), api_client_for("REQUESTER")
    r = accountant.post(f"{url}/request-additional-approval", {"new_amount": "9000.00", "reason": "Доставка"},
                        format="json", **head())
    assert r.status_code == 200 and r.json()["additional_approval_request"]["new_amount"] == "9000.00"
    assert requester.post(f"{url}/request-additional-approval", {"new_amount": "9000.00", "reason": "x"},
                          format="json", **head()).status_code == 404
    listed = ceo.get("/api/v1/payment-requests?awaiting=additional_approval").json()["results"]
    assert [x["id"] for x in listed] == [str(req.pk)]
    assert accountant.post(f"{url}/decline-additional", {"reason": "x"}, format="json", **head()).status_code == 404
    assert ceo.post(f"{url}/decline-additional", {"reason": "Нет"}, format="json", **head()).status_code == 200
    assert accountant.post(f"{url}/reopen", {"reason": "x"}, format="json", **head()).status_code == 404
    assert ceo.post(f"{url}/reopen", {"reason": "x"}, format="json", **head()).status_code == 409
    assert accountant.post(f"{url}/submit-for-verification", {}, format="json", **head()).status_code == 409

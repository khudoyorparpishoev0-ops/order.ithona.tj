"""Исправление операций заявки через раздел корректировок: запрос сотрудника → утверждение директора →
сторно в книге и пересчёт заявки одной транзакцией. Данные вымышленные."""
import uuid

import pytest

from apps.adjustments.models import AdjustmentRequest
from apps.ledger.models import JournalEntry
from apps.projects import services as project_services
from apps.requests import services
from apps.requests.models import ExpenseRecognition, OperationReversal, Payment, PaymentRequest
from apps.treasury.models import Reservation

from .conftest import D, add_doc, approved_request, as_user, bal, fund, pay, verify

pytestmark = pytest.mark.django_db
URL = "/api/v1/payment-requests"


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


def refresh(req):
    return PaymentRequest.unscoped.get(pk=req.pk)


def reserve(req):
    row = Reservation.unscoped.filter(payment_request_id=req.pk, status="ACTIVE").first()
    return row.amount if row else D("0.00")


def occupancy(env, req):
    with as_user(env.ceo):
        return project_services.check_budget(env.project.pk, "MATERIALS", D("0.00")).occupied


def ask(client, req, kind, row, reason="Ошибочная операция"):
    return client.post(f"{URL}/{req.pk}/corrections",
                       {"kind": kind, "operation_id": str(row.pk), "reason": reason}, format="json", **idem())


def approve(client, adjustment_id):
    return client.post(f"/api/v1/adjustments/{adjustment_id}/approve", {"comment": "ок"}, format="json", **idem())


def test_wrong_payment_corrected_through_adjustments(env, api_client_for):
    ceo, cashier, accountant, requester = (api_client_for(r) for r in ("CEO", "CASHIER", "ACCOUNTANT", "REQUESTER"))
    req = approved_request(env, amount="30000.00")
    pay(env, env.cashier, req, "10000.00")
    wrong, _, _ = pay(env, env.cashier, req, "12000.00")
    assert reserve(req) == D("8000.00") and bal(env.acc.office) == D("78000.00")
    before = occupancy(env, req)

    # заявителю команда не существует; бухгалтер не может запросить исправление чужой (кассира) оплаты
    assert ask(requester, req, "PAYMENT", wrong).status_code == 404
    assert ask(accountant, req, "PAYMENT", wrong).status_code == 404
    assert ask(cashier, req, "PAYMENT", wrong, reason=" ").status_code == 400
    asked = ask(cashier, req, "PAYMENT", wrong)
    assert asked.status_code == 201 and asked.json()["status"] == "REQUESTED"
    assert "journal_entry" not in str(asked.json())  # номер проводки кассиру не раскрывается
    adj_id = asked.json()["adjustment_id"]
    # до утверждения ничего не изменилось
    assert refresh(req).paid_total == D("22000.00") and bal(env.acc.office) == D("78000.00")
    assert approve(cashier, adj_id).status_code == 404  # утверждает только директор

    done = approve(ceo, adj_id)
    assert done.status_code == 200 and done.json()["status"] == "POSTED"
    after = refresh(req)
    assert (after.paid_total, after.payment_status) == (D("10000.00"), "PARTIALLY_PAID")
    assert bal(env.acc.office) == D("90000.00") and reserve(req) == D("20000.00")
    assert JournalEntry.unscoped.get(pk=wrong.entry_id).status == "REVERSED"
    assert OperationReversal.unscoped.get(payment_id=wrong.pk).adjustment_id == uuid.UUID(adj_id)
    assert occupancy(env, req) == before  # занятость = max(утверждено, …) — утверждённая сумма не изменилась
    # повторное утверждение ничего не меняет
    assert approve(ceo, adj_id).json()["status"] == "POSTED"
    assert OperationReversal.unscoped.count() == 1 and refresh(req).paid_total == D("10000.00")
    card = ceo.get(f"{URL}/{req.pk}/payments").json()["results"]
    assert {p["id"]: p["is_reversed"] for p in card}[str(wrong.pk)] is True


def test_handler_failure_rolls_back_reversal_and_approval(env, api_client_for, monkeypatch):
    ceo, cashier = api_client_for("CEO"), api_client_for("CASHIER")
    req = approved_request(env, amount="30000.00")
    wrong, _, _ = pay(env, env.cashier, req, "12000.00")
    adj_id = ask(cashier, req, "PAYMENT", wrong).json()["adjustment_id"]

    def boom(*a, **kw):
        raise RuntimeError("сбой пересчёта заявки")

    monkeypatch.setattr(services, "on_entry_reversed", boom)
    ceo.raise_request_exception = False
    assert approve(ceo, adj_id).status_code == 500
    monkeypatch.undo()
    assert AdjustmentRequest.unscoped.get(pk=adj_id).status == "REQUESTED"
    assert JournalEntry.unscoped.get(pk=wrong.entry_id).status == "POSTED"
    assert not JournalEntry.unscoped.filter(reversal_of_id=wrong.entry_id).exists()
    assert refresh(req).paid_total == D("12000.00") and bal(env.acc.office) == D("88000.00")
    assert approve(ceo, adj_id).json()["status"] == "POSTED"  # после устранения сбоя проводится как обычно
    assert refresh(req).paid_total == D("0.00") and bal(env.acc.office) == D("100000.00")


def test_recognized_expense_and_supplier_refund_corrected(env, api_client_for):
    ceo, cashier = api_client_for("CEO"), api_client_for("CASHIER")
    req = approved_request(env, amount="30000.00")
    pay(env, env.cashier, req, "20000.00")
    doc = add_doc(env, env.accountant, req, "15000.00")
    verify(env, env.ceo, req, doc)
    rec = ExpenseRecognition.unscoped.get(allocation_id=doc.pk)
    assert refresh(req).recognized_total == D("15000.00")
    with as_user(env.cashier):
        refund, _ = services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("3000.00"),
                                    idempotency_key=str(uuid.uuid4()))
    assert refresh(req).refunded_total == D("3000.00") and bal(env.acc.office) == D("83000.00")

    # признание расхода провёл директор — он же запрашивает и утверждает (фиксируется как self_approved)
    adj = ask(ceo, req, "RECOGNITION", rec)
    assert adj.status_code == 201
    assert approve(ceo, adj.json()["adjustment_id"]).json()["status"] == "POSTED"
    now = refresh(req)
    assert now.recognized_total == D("0.00") and now.payable_base == D("0.00")
    assert now.prepaid == D("17000.00")  # оплачено 20000 − возврат 3000: снова аванс 1210 без документов
    assert AdjustmentRequest.unscoped.get(pk=adj.json()["adjustment_id"]).self_approved is True

    # Возврат поставщика: проводка несёт признак заявки — кассир запрашивает исправление своего возврата,
    # директор утверждает; деньги уходят из кассы обратно в аванс 1210, показатели заявки пересчитаны.
    reserve_before = reserve(req)
    asked = ask(cashier, req, "REFUND", refund)
    assert asked.status_code == 201, asked.content
    assert refresh(req).refunded_total == D("3000.00") and bal(env.acc.office) == D("83000.00")
    assert approve(ceo, asked.json()["adjustment_id"]).json()["status"] == "POSTED"
    now = refresh(req)
    assert now.refunded_total == D("0.00") and now.prepaid == D("20000.00") and now.paid_net == D("20000.00")
    assert bal(env.acc.office) == D("80000.00")
    assert reserve(req) == reserve_before - D("3000.00")
    assert JournalEntry.unscoped.get(pk=refund.entry_id).status == "REVERSED"
    # повторное утверждение ничего не меняет
    approve(ceo, asked.json()["adjustment_id"])
    assert refresh(req).refunded_total == D("0.00") and bal(env.acc.office) == D("80000.00")
    # уже сторнированное признание повторно не корректируется
    assert ask(ceo, req, "RECOGNITION", rec).status_code in (400, 409, 422)


def test_closed_request_refused_until_reopen(env, api_client_for):
    ceo, cashier = api_client_for("CEO"), api_client_for("CASHIER")
    req = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    payment, _, _ = pay(env, env.cashier, req, "900.00")
    doc = add_doc(env, env.accountant, req, "900.00", doc_type="CASH_RECEIPT")
    verify(env, env.ceo, req, doc)
    with as_user(env.ceo):
        services.close(req.pk)
    assert refresh(req).is_closed
    assert ask(cashier, req, "PAYMENT", payment).status_code == 404  # закрытая заявка кассиру не видна
    refused = ask(ceo, req, "PAYMENT", payment)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "request_closed"
    assert not AdjustmentRequest.unscoped.exists()
    reopened = ceo.post(f"{URL}/{req.pk}/reopen", {"reason": "ошибочная оплата"}, format="json", **idem())
    assert reopened.status_code == 200
    asked = ask(cashier, req, "PAYMENT", payment)
    assert asked.status_code == 201
    # заявку снова закрыли до утверждения — утверждение отклоняется, книга не меняется
    with as_user(env.ceo):
        services.close(req.pk)
    assert approve(ceo, asked.json()["adjustment_id"]).status_code == 409
    assert JournalEntry.unscoped.get(pk=Payment.unscoped.get(pk=payment.pk).entry_id).status == "POSTED"


def test_request_numbers_do_not_reveal_hidden_operations(env):
    """Номера заявок — отдельный ряд: конфиденциальные оплаты директора и его операции номера не расходуют."""
    fund(env.ceo, env.acc.home, "5000.00")
    first = approved_request(env, amount="1000.00")
    pay(env, env.ceo, first, "1000.00", account=env.acc.home)
    second = approved_request(env, amount="1000.00")
    assert second.number == first.number + 1

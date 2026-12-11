"""Журнал аудита (ТЗ п. 43): каждая команда заявок, подотчёта и поступлений оставляет событие с исполнителем —
кто создал, утвердил, оплатил, прикрепил, проверил, закрыл, запросил и провёл исправление. Данные вымышленные."""
import pytest

from apps.accountable import services as accountable
from apps.adjustments.testing import approved_adjustment
from apps.audit.models import AuditEvent
from apps.counterparties.models import Customer
from apps.projects.models import Contract
from apps.receivables import services as receivables
from apps.requests import services
from apps.requests.models import ExpenseRecognition

from .conftest import D, add_doc, approved_request, as_user, key, make_request, pay, verify

pytestmark = pytest.mark.django_db


def test_every_command_leaves_audit_event_with_actor(env):
    ceo, cashier, accountant, requester = env.ceo, env.cashier, env.accountant, env.requester
    expected = []  # (действие, исполнитель)

    def did(action, user):
        expected.append((action, user))

    # --- согласование
    draft = make_request(env, requester, "1000.00")
    did("request.created", requester)
    with as_user(requester):
        services.update_request(draft.pk, {"purpose": "Уточнённое назначение"})
        services.submit(draft.pk)
        services.withdraw(draft.pk)
        services.submit(draft.pk)
    did("request.updated", requester), did("request.submitted", requester), did("request.withdrawn", requester)
    with as_user(ceo):
        services.return_for_rework(draft.pk, "Уточните количество")
    did("request.returned", ceo)
    with as_user(requester):
        services.submit(draft.pk)
    with as_user(ceo):
        services.reject(draft.pk, "Не требуется")
    did("request.rejected", ceo)
    cancelled = approved_request(env, amount="500.00")
    with as_user(ceo):
        services.cancel(cancelled.pk, "Отпала необходимость")
    did("request.cancelled", ceo)

    # --- оплата, документы, закрытие, повторное открытие, исправление
    req = approved_request(env, amount="10000.00")
    did("request.approved", ceo)
    with as_user(ceo):
        services.assign(req.pk, cashier.pk)
        services.assign(req.pk, accountant.pk)
    did("request.assigned", ceo)
    payment, _, _ = pay(env, cashier, req, "6000.00")
    did("request.paid", cashier)
    with as_user(cashier):
        services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("1000.00"), idempotency_key=key())
    did("request.supplier_refund", cashier)
    with as_user(accountant):
        services.request_additional_approval(req.pk, new_amount=D("11000.00"), reason="Доставка")
    did("request.additional_requested", accountant)
    with as_user(ceo):
        services.decline_additional(req.pk, "Нет")
        services.approve_additional(req.pk, new_amount=D("11000.00"), comment="Согласовано")
    did("request.additional_declined", ceo), did("request.approved_additional", ceo)
    alloc = add_doc(env, accountant, req, "5000.00")
    did("request.document_registered", accountant)
    with as_user(accountant):
        services.submit_for_verification(req.pk)
    did("request.submitted_for_verification", accountant)
    verify(env, ceo, req, alloc)
    did("request.document_checked", ceo)
    with as_user(ceo):
        rec = ExpenseRecognition.objects.get(request=req)
        adj = approved_adjustment(env.company, ceo, target_id=rec.entry_id)
        services.reverse_operation(req.pk, kind="RECOGNITION", operation_id=rec.pk, adjustment_id=adj,
                                   reason="Не тот документ")
    did("request.operation_reversed", ceo)
    small = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    pay(env, cashier, small, "900.00")
    doc = add_doc(env, accountant, small, "900.00", doc_type="CASH_RECEIPT")
    verify(env, ceo, small, doc)
    with as_user(ceo):
        services.close(small.pk)
        services.reopen(small.pk, "Проверка")
    did("request.closed", ceo), did("request.reopened", ceo)

    # --- подотчёт
    adv = approved_request(env, amount="4000.00")
    with as_user(cashier):
        issue = accountable.issue(adv.pk, from_account_id=env.acc.office.pk, amount=D("4000.00"),
                                  idempotency_key=key())
    did("accountable.issued", cashier)
    with as_user(accountant):
        accountable.confirm_issue(issue.pk, key())
        back = accountable.return_funds(adv.pk, amount=D("4000.00"), idempotency_key=key())
    did("accountable.issue_confirmed", accountant), did("accountable.return_sent", accountant)
    with as_user(cashier):
        accountable.confirm_return(back.pk, key())
    did("accountable.return_confirmed", cashier)

    # --- поступления заказчика
    customer = Customer.unscoped.create(company=env.company, name="ООО «Тест-Заказчик»")
    env.project.customer = customer
    env.project.save()
    contract = Contract.unscoped.create(company=env.company, project=env.project, number="Д-А1",
                                        amount=D("50000.00"))
    with as_user(ceo):
        receivables.register_receipt({"contract_id": contract.pk, "kind": "ADVANCE", "amount": D("20000.00"),
                                      "money_account_id": env.acc.onhand.pk}, key())
        receivables.accept_work({"contract_id": contract.pk, "amount": D("5000.00")}, key())
        receivables.refund_customer({"contract_id": contract.pk, "amount": D("1000.00"),
                                     "money_account_id": env.acc.onhand.pk, "reason": "Уменьшение объёма"}, key())
    for action in ("receivables.receipt_registered", "receivables.work_accepted", "receivables.customer_refund"):
        did(action, ceo)

    events = {(e.action, e.actor_id, e.actor_role) for e in AuditEvent.objects.filter(company=env.company)}
    missing = [(action, user.role) for action, user in expected if (action, user.pk, user.role) not in events]
    assert not missing, missing
    # каждая проводка книги тоже оставила событие
    assert any(a == "ledger.entry_posted" for a, _, _ in events) and payment.entry_id


def test_refused_close_is_audited_even_though_request_is_rolled_back(env, api_client_for):
    """Отказ в закрытии (бухгалтер при лимите 0, решение №7) фиксируется в журнале, хотя команда откатилась."""
    import uuid

    from apps.requests.models import PaymentRequest

    req = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    pay(env, env.cashier, req, "900.00")
    alloc = add_doc(env, env.accountant, req, "900.00", doc_type="CASH_RECEIPT")
    verify(env, env.ceo, req, alloc)
    refused = api_client_for("ACCOUNTANT").post(f"/api/v1/payment-requests/{req.pk}/close", {}, format="json",
                                                HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert refused.status_code >= 400 and not PaymentRequest.unscoped.get(pk=req.pk).is_closed
    event = AuditEvent.objects.filter(company=env.company, action="request.close_refused").get()
    assert (event.actor_id, event.actor_role, event.object_id) == (env.accountant.pk, "ACCOUNTANT", str(req.pk))

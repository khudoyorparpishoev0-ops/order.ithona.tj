"""Покрытие журнала аудита (ТЗ §43): каждая финансовая команда ledger / treasury / adjustments оставляет
событие в хеш-цепочке с действующим лицом. Суммы и названия вымышленные."""
import uuid

import pytest

from apps.adjustments import services as adjustments
from apps.audit.models import AuditEvent
from apps.audit.services import verify_chain
from apps.ledger.services import Line, close_period, reopen_period
from apps.treasury import fx, services
from apps.treasury.tests.conftest import D, as_user, fund, key

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)


def events(company):
    return AuditEvent.objects.filter(company_id=company.pk).order_by("seq")


def step(company, user, expected, fn):
    """Выполняет команду и проверяет, что появились ожидаемые события с действующим лицом — исполнителем."""
    before = events(company).count()
    with as_user(user):
        result = fn()
    new = list(events(company)[before:])
    actions = [e.action for e in new]
    for action in expected:
        assert action in actions, f"нет события {action}; есть {actions}"
    assert all(e.actor_id == user.pk and e.actor_role == user.role for e in new), actions
    return result


def test_every_financial_command_writes_audit_event(company, ceo, users, acc):
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    cid, cp, req = company.pk, uuid.uuid4(), uuid.uuid4()
    base = {"company_id": cid, "actor_id": ceo.pk}

    step(company, ceo, ["treasury.opening_balance_set", "ledger.entry_posted"],
         lambda: fund(ceo, acc.office, "5000.00"))
    step(company, ceo, ["treasury.opening_balance_set"], lambda: fund(ceo, acc.onhand, "2000.00"))
    step(company, ceo, ["treasury.money_received"], lambda: services.receive_to_account(
        **base, money_account_id=acc.onhand.pk, amount=D("900.00"), operation_type="CUST_ADVANCE",
        entry_date=TODAY, idempotency_key=key(),
        credit_line=Line("2020", "CREDIT", D("900.00"), counterparty_id=cp, project_id=uuid.uuid4())))
    step(company, ceo, ["treasury.money_paid_out"], lambda: services.pay_out_from_account(
        **base, money_account_id=acc.onhand.pk, amount=D("100.00"), operation_type="CUST_REFUND_ADV",
        entry_date=TODAY, idempotency_key=key(),
        debit_line=Line("2020", "DEBIT", D("100.00"), counterparty_id=cp, project_id=uuid.uuid4())))

    # резерв: создание, уменьшение, восстановление, освобождение
    step(company, ceo, ["treasury.reservation_created"], lambda: services.create_reservation(
        **base, payment_request_id=req, currency="TJS", amount=D("1000.00"), funding_mode="FUNDED"))
    pay_key = key()
    pay = {"company_id": cid, "actor_id": cashier.pk, "money_account_id": acc.office.pk, "amount": D("300.00"),
           "counterparty_id": cp, "payment_request_id": req, "operation_type": "PAY_CASHIER", "entry_date": TODAY,
           "idempotency_key": pay_key}
    step(company, cashier, ["treasury.payment_made"], lambda: services.pay_from_account(**pay))
    replayed = events(company).count()
    with as_user(cashier):
        services.pay_from_account(**pay)  # повтор с тем же ключом второго события не создаёт
    assert events(company).count() == replayed
    res = {"company_id": cid, "actor_id": cashier.pk, "payment_request_id": req}
    step(company, cashier, ["treasury.reservation_consumed"],
         lambda: services.consume_reservation(**res, amount=D("300.00"), reason="Оплата"))
    step(company, cashier, ["treasury.reservation_restored"],
         lambda: services.restore_reservation(**res, amount=D("50.00"), reason="Возврат в кассу"))
    step(company, ceo, ["treasury.reservation_released"], lambda: services.release_reservation(
        **base, payment_request_id=req, reason="Закрытие заявки"))

    # передачи
    t = step(company, ceo, ["treasury.transfer_created"], lambda: services.create_transfer(
        **base, from_account_id=acc.onhand.pk, to_account_id=acc.office.pk, amount=D("400.00"), purpose="В кассу",
        idempotency_key=key()))
    step(company, ceo, ["treasury.transfer_sent"], lambda: services.send_transfer(
        **base, transfer_id=t.pk, idempotency_key=key()))
    step(company, cashier, ["treasury.transfer_received"], lambda: services.confirm_transfer(
        company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, received_amount=D("400.00"), idempotency_key=key()))
    t2 = step(company, cashier, ["treasury.transfer_created"], lambda: services.create_transfer(
        company_id=cid, actor_id=cashier.pk, from_account_id=acc.office.pk, to_ceo=True, amount=D("10.00"),
        purpose="x", idempotency_key=key()))
    step(company, cashier, ["treasury.transfer_cancelled"], lambda: services.cancel_transfer(
        company_id=cid, actor_id=cashier.pk, transfer_id=t2.pk))
    step(company, ceo, ["treasury.transfer_instant"], lambda: services.instant_transfer(
        **base, from_account_id=acc.onhand.pk, to_account_id=acc.home.pk, amount=D("200.00"), purpose="x",
        idempotency_key=key()))

    # курс, сверка, кассовая корректировка
    step(company, ceo, ["treasury.fx_rate_recorded"], lambda: fx.record_rate(
        **base, currency="USD", rate=D("10.50000000"), rate_date=TODAY))
    rec = step(company, cashier, ["treasury.cash_discrepancy"], lambda: services.reconcile_cash(
        company_id=cid, actor_id=cashier.pk, money_account_id=acc.office.pk, day=TODAY, actual=D("5090.00"),
        idempotency_key=key(), explanation="Не хватает 10"))
    adj = step(company, cashier, ["adjustments.requested"], lambda: adjustments.request_adjustment(
        company_id=cid, actor_id=cashier.pk, target_type="cash_reconciliation", target_id=rec.pk,
        reason="Недостача при пересчёте", corrected_data=None, idempotency_key=key()))
    step(company, ceo, ["adjustments.approved_and_posted", "treasury.cash_correction_posted", "ledger.entry_posted"],
         lambda: adjustments.approve_adjustment(**base, adjustment_id=adj.pk))

    # корректировка проводки: отказ и сторно
    entry = step(company, accountant, ["treasury.money_received"], lambda: services.receive_to_account(
        company_id=cid, actor_id=accountant.pk, money_account_id=acc.bank.pk, amount=D("70.00"),
        operation_type="OTHER_INCOME", entry_date=TODAY, idempotency_key=key(),
        credit_line=Line("4020", "CREDIT", D("70.00"))))
    rejected = step(company, accountant, ["adjustments.requested"], lambda: adjustments.request_adjustment(
        company_id=cid, actor_id=accountant.pk, target_type="journal_entry", target_id=entry.pk,
        reason="Ошибка суммы", corrected_data=None, idempotency_key=key()))
    step(company, ceo, ["adjustments.rejected"], lambda: adjustments.reject_adjustment(
        **base, adjustment_id=rejected.pk, reason="Не подтверждено"))
    again = step(company, accountant, ["adjustments.requested"], lambda: adjustments.request_adjustment(
        company_id=cid, actor_id=accountant.pk, target_type="journal_entry", target_id=entry.pk,
        reason="Поступление внесено ошибочно", corrected_data=None, idempotency_key=key()))
    step(company, ceo, ["adjustments.approved_and_posted", "ledger.entry_reversed"],
         lambda: adjustments.approve_adjustment(**base, adjustment_id=again.pk))

    assert verify_chain(company.pk).ok


def test_period_commands_write_audit_event(company, ceo):
    prev = (TODAY.replace(day=1) - __import__("datetime").timedelta(days=1)).replace(day=1)
    period = step(company, ceo, ["ledger.period_closed"], lambda: close_period(
        company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=prev))
    step(company, ceo, ["ledger.period_reopened"], lambda: reopen_period(
        company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="Пропущен документ"))

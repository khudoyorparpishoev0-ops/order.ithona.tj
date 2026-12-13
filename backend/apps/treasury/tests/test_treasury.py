"""Казначейство: T-02, T-03, T-17, T-18, T-28, T-29 из docs/TEST_PLAN.md и инварианты T-01…T-10 контракта."""
import datetime as dt
import uuid

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.models import Sum

from apps.adjustments.testing import approved_adjustment as aa
from apps.core.rls import rls_context
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import (
    AdjustmentNotApproved,
    IdempotencyConflict,
    InsufficientFunds,
    InvalidLine,
    OpeningSourceConflict,
    PeriodClosed,
)
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line
from apps.treasury import selectors, services
from apps.treasury.exceptions import (
    AlreadyReconciled,
    DirectionNotAllowed,
    Forbidden,
    InstantNotAllowed,
    InsufficientFreeFunds,
    InvalidState,
    NotFound,
    TreasuryError,
)
from apps.treasury.models import MoneyAccount, MoneyAccountBalance, Reservation, ReservationEvent, Transfer

from .conftest import D, as_user, bal, fund, key

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)


def transit(company, currency="TJS"):
    return bal(services.get_transit_account(company.pk, currency))


def total_money(company):
    """Все деньги компании в TJS-счетах, включая деньги в пути и подотчёт."""
    return MoneyAccountBalance.unscoped.filter(company=company, money_account__currency="TJS").aggregate(
        s=Sum("balance"))["s"]


def assert_cache_matches_journal(company):
    """T-01 / инвариант 14: кэш остатков равен пересчёту из журнала."""
    for acc in MoneyAccount.unscoped.filter(company=company):
        lines = EntryLine.unscoped.filter(company=company, money_account_id=acc.pk, account_code=acc.ledger_code)
        debit = lines.filter(side="DEBIT").aggregate(a=Sum("amount"), b=Sum("amount_base"))
        credit = lines.filter(side="CREDIT").aggregate(a=Sum("amount"), b=Sum("amount_base"))
        row = MoneyAccountBalance.unscoped.get(money_account=acc)
        assert row.balance == (debit["a"] or 0) - (credit["a"] or 0), acc.kind
        assert row.balance_base == (debit["b"] or 0) - (credit["b"] or 0), acc.kind
        assert row.balance >= 0


def mk_transfer(user, src, dst=None, amount="500.00", **kw):
    with as_user(user):
        return services.create_transfer(company_id=user.company_id, actor_id=user.pk, from_account_id=src.pk,
                                        to_account_id=dst and dst.pk, amount=D(amount), purpose="Тестовая передача",
                                        idempotency_key=key(), **kw)


def send(user, t, k=None):
    with as_user(user):
        return services.send_transfer(company_id=user.company_id, actor_id=user.pk, transfer_id=t.pk,
                                      idempotency_key=k or key())


def confirm(user, t, amount=None, k=None, **kw):
    with as_user(user):
        return services.confirm_transfer(company_id=user.company_id, actor_id=user.pk, transfer_id=t.pk,
                                         received_amount=D(amount) if amount is not None else t.amount,
                                         idempotency_key=k or key(), **kw)


# ------------------------------------------------------------------ счета, начальные остатки, T-01

def test_accounts_created_with_canonical_ledger_codes(company, users, acc):
    assert (acc.onhand.ledger_code, acc.home.ledger_code, acc.office.ledger_code) == ("1005", "1010", "1020")
    assert (acc.bank.ledger_code, acc.adv.ledger_code) == ("1030", "1100")
    assert acc.onhand.is_confidential and acc.home.is_confidential and not acc.office.is_confidential
    assert acc.home.responsible_user_id == users["CEO"].pk  # домашнюю кассу ведёт только директор
    with as_user(users["ACCOUNTANT"]), pytest.raises(Forbidden):
        services.create_money_account(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, kind="BANK",
                                      name="x", currency="TJS")
    with as_user(users["CEO"]), pytest.raises(InvalidState):  # 1005 — один на валюту
        services.create_money_account(company_id=company.pk, actor_id=users["CEO"].pk, kind="CEO_ON_HAND",
                                      name="дубль", currency="TJS")
    with pytest.raises(DatabaseError), transaction.atomic():  # признак конфиденциальности задаётся видом счёта
        MoneyAccount.unscoped.filter(pk=acc.home.pk).update(is_confidential=False)


def test_t01_opening_balance_and_cache_equals_journal(company, ceo, users, acc):
    entry = fund(ceo, acc.office, "1000.00")
    assert entry.operation_type == "OPENING_PROVISIONAL" and not entry.is_confidential
    assert fund(ceo, acc.home, "5000.00").is_confidential is True
    assert (bal(acc.office), bal(acc.home)) == (D("1000.00"), D("5000.00"))
    with pytest.raises(OpeningSourceConflict):  # повторный ввод остатка того же счёта — двойной учёт
        fund(ceo, acc.office, "1.00")
    with as_user(users["CASHIER"]), pytest.raises(Forbidden):
        services.set_opening_balance(company_id=company.pk, actor_id=users["CASHIER"].pk, entry_date=TODAY,
                                     money_account_id=acc.office.pk, amount=D("5"), idempotency_key=key())
    assert_cache_matches_journal(company)


def test_t01_balance_never_negative(company, ceo, users, acc):
    fund(ceo, acc.office, "100.00")
    cashier = users["CASHIER"]
    with as_user(cashier), pytest.raises(InsufficientFunds) as err:
        services.pay_from_account(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                  amount=D("100.01"), counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(),
                                  operation_type="PAY_CASHIER", entry_date=TODAY, idempotency_key=key())
    assert "100" not in str(err.value.detail)  # ошибка не раскрывает остаток
    assert bal(acc.office) == D("100.00") and JournalEntry.unscoped.filter(company=company).count() == 1
    with pytest.raises(DatabaseError), transaction.atomic():  # CHECK в БД — последний рубеж
        MoneyAccountBalance.unscoped.filter(money_account=acc.office).update(balance=D("-0.01"))


def test_money_line_must_match_account(company, ceo, acc):
    from apps.ledger.services import post_entry

    with pytest.raises(InvalidLine):  # счёт плана не соответствует денежному счёту
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="CORRECTION", entry_date=TODAY,
                   idempotency_key=key(), lines=[Line("1030", "DEBIT", D("5"), money_account_id=acc.office.pk),
                                                 Line("3090", "CREDIT", D("5"))])
    with pytest.raises(InvalidLine):  # несуществующий денежный счёт
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="CORRECTION", entry_date=TODAY,
                   idempotency_key=key(), lines=[Line("1020", "DEBIT", D("5"), money_account_id=uuid.uuid4()),
                                                 Line("3090", "CREDIT", D("5"))])


# ------------------------------------------------------------------ T-02: передача в домашнюю кассу

def test_t02_ceo_on_hand_to_home_cash_instant(company, ceo, users, acc):
    fund(ceo, acc.onhand, "1000.00")
    with as_user(ceo):
        k = key()
        args = {"company_id": company.pk, "actor_id": ceo.pk, "from_account_id": acc.onhand.pk,
                "to_account_id": acc.home.pk, "amount": D("600.00"), "purpose": "В домашнюю кассу"}
        t = services.instant_transfer(idempotency_key=k, **args)
        assert services.instant_transfer(idempotency_key=k, **args).pk == t.pk  # повтор не дублирует
        with pytest.raises(IdempotencyConflict):
            services.instant_transfer(idempotency_key=k, **{**args, "amount": D("601.00")})
    assert (t.status, t.kind, t.is_confidential) == ("RECEIVED", "INSTANT", True)
    assert (bal(acc.onhand), bal(acc.home)) == (D("400.00"), D("600.00"))
    assert t.send_entry.operation_type == "TRANSFER_INSTANT" and t.send_entry.is_confidential
    assert not MoneyAccount.unscoped.filter(company=company, kind="TRANSIT").exists()  # 1040 не используется
    assert JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_INSTANT").count() == 1
    assert_cache_matches_journal(company)


def test_t02_instant_only_ceo_and_only_allowed_pairs(company, ceo, users, acc):
    fund(ceo, acc.onhand, "1000.00")
    fund(ceo, acc.office, "1000.00")
    args = {"company_id": company.pk, "amount": D("10.00"), "purpose": "x"}
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        u = users[role]
        with as_user(u), pytest.raises(NotFound):
            services.instant_transfer(actor_id=u.pk, from_account_id=acc.onhand.pk, to_account_id=acc.home.pk,
                                      idempotency_key=key(), **args)
    with as_user(ceo):
        for src, dst in ((acc.office, acc.home), (acc.onhand, acc.office), (acc.onhand, acc.home_usd),
                         (acc.onhand, acc.onhand)):
            with pytest.raises(InstantNotAllowed):
                services.instant_transfer(actor_id=ceo.pk, from_account_id=src.pk, to_account_id=dst.pk,
                                          idempotency_key=key(), **args)
        with pytest.raises(InsufficientFunds):
            services.instant_transfer(actor_id=ceo.pk, from_account_id=acc.onhand.pk, to_account_id=acc.home.pk,
                                      idempotency_key=key(), **{**args, "amount": D("1000.01")})
        services.instant_transfer(actor_id=ceo.pk, from_account_id=acc.onhand.pk, to_account_id=acc.bank.pk,
                                  idempotency_key=key(), **args)  # с рук на банковский счёт — разрешено
    assert bal(acc.bank) == D("10.00")


def test_t02_office_to_ceo_through_transit(company, ceo, users, acc):
    """Кассир передаёт деньги директору, не зная его счетов; счёт зачисления директор выбирает сам."""
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "1000.00")
    with as_user(cashier), pytest.raises(NotFound):  # указать домашнюю кассу по id кассир не может
        services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                 to_account_id=acc.home.pk, amount=D("1"), purpose="x", idempotency_key=key())
    t = mk_transfer(cashier, acc.office, None, "700.00", to_ceo=True)
    assert (t.to_account_id, t.receiver_id, t.status) == (None, ceo.pk, "CREATED")
    assert total_money(company) == D("1000.00")
    t = send(cashier, t)
    assert t.status == "AWAITING_CONFIRMATION"
    # деньги в пути: уже не в офисной кассе и ещё не в домашней — сумма не в двух кассах
    assert (bal(acc.office), bal(acc.home), transit(company)) == (D("300.00"), D("0.00"), D("700.00"))
    assert total_money(company) == D("1000.00")
    with pytest.raises(TreasuryError):
        confirm(ceo, t)  # директор обязан выбрать счёт зачисления
    with pytest.raises(DirectionNotAllowed):
        confirm(ceo, t, to_account_id=acc.bank.pk)
    t = confirm(ceo, t, to_account_id=acc.home.pk)
    assert (t.status, t.to_account_id, t.target_account_id) == ("RECEIVED", None, acc.home.pk)
    assert (bal(acc.office), bal(acc.home), transit(company)) == (D("300.00"), D("700.00"), D("0.00"))
    assert total_money(company) == D("1000.00")
    with as_user(cashier):  # кассир видит получателя только как «Генеральный директор»
        mine = selectors.get_transfer(company.pk, cashier.pk, t.pk)
        assert selectors.transfer_party(mine, "to") == {"display": "Генеральный директор"}
    assert_cache_matches_journal(company)


# ------------------------------------------------------------------ T-03: из домашней кассы в офисную

def test_t03_home_to_office_through_transit(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.home, "2000.00")
    t = mk_transfer(ceo, acc.home, acc.office, "500.00")
    assert total_money(company) == D("2000.00") and JournalEntry.unscoped.filter(company=company).count() == 1
    t = send(ceo, t)
    assert (bal(acc.home), bal(acc.office), transit(company)) == (D("1500.00"), D("0.00"), D("500.00"))
    assert t.send_entry.is_confidential  # проводка по 1010 скрыта целиком
    # сальдо 1040 = незавершённые передачи
    pending = Transfer.unscoped.filter(company=company, status="AWAITING_CONFIRMATION").aggregate(s=Sum("amount"))
    assert pending["s"] == transit(company)
    k = key()
    t = confirm(cashier, t, k=k)
    assert t.status == "RECEIVED" and not t.receive_entry.is_confidential
    assert (bal(acc.home), bal(acc.office), transit(company)) == (D("1500.00"), D("500.00"), D("0.00"))
    assert confirm(cashier, t, k=k).pk == t.pk  # повтор подтверждения не дублирует
    assert JournalEntry.unscoped.filter(company=company, source_id=t.pk).count() == 2
    assert bal(acc.office) == D("500.00")
    with pytest.raises(InvalidState):
        confirm(cashier, t)  # другой ключ после завершения — отказ
    assert total_money(company) == D("2000.00")
    assert_cache_matches_journal(company)


def test_t03_sender_shown_to_cashier_as_ceo_without_account(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.home, "2000.00")
    t = send(ceo, mk_transfer(ceo, acc.home, acc.office, "500.00"))
    with as_user(cashier):
        mine = selectors.get_transfer(company.pk, cashier.pk, t.pk)
        party = selectors.transfer_party(mine, "from")
        assert party == {"display": "Генеральный директор"}  # ни id, ни вида счёта
        assert selectors.transfer_party(mine, "to")["id"] == str(acc.office.pk)
    with as_user(ceo):
        assert selectors.transfer_party(t, "from")["kind"] == "HOME_CASH"


def test_t03_only_participants_act(company, ceo, users, acc):
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    fund(ceo, acc.home, "2000.00")
    t = mk_transfer(ceo, acc.home, acc.office, "500.00")
    with pytest.raises(Forbidden):
        send(cashier, t)  # отправляет только отправитель
    with pytest.raises(NotFound):
        send(accountant, t)  # посторонний не видит передачу
    t = send(ceo, t)
    with pytest.raises(Forbidden):
        confirm(ceo, t)  # подтверждает только получатель, даже директор не может за кассира
    with pytest.raises(NotFound):
        confirm(accountant, t)
    with pytest.raises(InvalidState):
        with as_user(ceo):
            services.cancel_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk)  # уже отправлена
    assert transit(company) == D("500.00")


def test_t03_cancel_only_from_created(company, ceo, users, acc):
    fund(ceo, acc.home, "2000.00")
    t = mk_transfer(ceo, acc.home, acc.office, "500.00")
    with as_user(users["CASHIER"]), pytest.raises(Forbidden):
        services.cancel_transfer(company_id=company.pk, actor_id=users["CASHIER"].pk, transfer_id=t.pk)
    with as_user(ceo):
        t = services.cancel_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk)
    assert t.status == "CANCELLED" and bal(acc.home) == D("2000.00")
    with pytest.raises(InvalidState):
        send(ceo, t)
    assert JournalEntry.unscoped.filter(company=company).count() == 1  # только начальный остаток


def test_t03_discrepancy_posts_received_and_keeps_difference_in_transit(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.home, "2000.00")
    t = send(ceo, mk_transfer(ceo, acc.home, acc.office, "500.00"))
    with pytest.raises(TreasuryError):
        confirm(cashier, t, "500.01")  # больше отправленного — только корректировкой
    t = confirm(cashier, t, "450.00")
    assert (t.status, t.received_amount) == ("DISCREPANCY", D("450.00"))
    assert t.receive_entry.operation_type == "TRANSFER_RECEIVE_PART"
    # проведено фактически полученное; разница осталась на 1040; автоматического исправления нет
    assert (bal(acc.home), bal(acc.office), transit(company)) == (D("1500.00"), D("450.00"), D("50.00"))
    adj = aa(company, ceo, "transfer", t.pk)
    with as_user(ceo), pytest.raises(AdjustmentNotApproved):  # корректировка не существует
        services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, resolution="RETURN",
                                     adjustment_id=uuid.uuid4(), idempotency_key=key(), reason="нет корректировки")
    with as_user(ceo), pytest.raises(AdjustmentNotApproved):  # утверждена, но по другому объекту
        services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, resolution="RETURN",
                                     adjustment_id=aa(company, ceo, "transfer", uuid.uuid4()),
                                     idempotency_key=key(), reason="чужая корректировка")
    assert transit(company) == D("50.00")
    with as_user(cashier), pytest.raises(Forbidden):
        services.resolve_discrepancy(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                     resolution="RETURN", adjustment_id=adj, idempotency_key=key(),
                                     reason="x")
    with as_user(ceo):
        with pytest.raises(TreasuryError):  # без причины
            services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk,
                                         resolution="RETURN", adjustment_id=adj, idempotency_key=key(),
                                         reason=" ")
        t = services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk,
                                         resolution="RETURN", adjustment_id=adj, idempotency_key=key(),
                                         reason="Пересчёт: 50 осталось в домашней кассе")
    assert (bal(acc.home), bal(acc.office), transit(company)) == (D("1550.00"), D("450.00"), D("0.00"))
    assert total_money(company) == D("2000.00")
    assert_cache_matches_journal(company)


def test_t03_discrepancy_loss(company, ceo, users, acc):
    fund(ceo, acc.home, "2000.00")
    t = confirm(users["CASHIER"], send(ceo, mk_transfer(ceo, acc.home, acc.office, "500.00")), "480.00")
    adj = aa(company, ceo, "transfer", t.pk)
    with as_user(ceo):
        services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, resolution="LOSS",
                                     adjustment_id=adj, idempotency_key=key(), reason="Потеря при передаче")
        assert ledger_selectors.account_balance(company.pk, "6090").amount_base == D("20.00")
        with pytest.raises(InvalidState):
            services.resolve_discrepancy(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk,
                                         resolution="RETURN", adjustment_id=adj, idempotency_key=key(),
                                         reason="повторно")
    assert transit(company) == D("0.00") and total_money(company) == D("1980.00")


def test_transfer_directions_and_validation(company, ceo, users, acc):
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    fund(ceo, acc.office, "1000.00")
    with pytest.raises(DirectionNotAllowed):
        mk_transfer(ceo, acc.onhand, acc.home)  # только мгновенной передачей
    with pytest.raises(DirectionNotAllowed):
        mk_transfer(ceo, acc.home_usd, acc.office)  # разные валюты — это обмен
    with pytest.raises(DirectionNotAllowed):
        mk_transfer(cashier, acc.office, acc.adv)  # в подотчёт — только как выдача по заявке
    with pytest.raises(TreasuryError):
        mk_transfer(cashier, acc.office, acc.adv, kind="ADVANCE_ISSUE")  # без заявки
    with pytest.raises(NotFound):
        mk_transfer(accountant, acc.office, acc.bank)  # чужая касса для роли не существует (D-11)
    with pytest.raises(InvalidLine):
        mk_transfer(cashier, acc.office, acc.bank, "0.00")
    with pytest.raises(InsufficientFunds):
        send(cashier, mk_transfer(cashier, acc.office, acc.bank, "1000.01"))
    assert bal(acc.office) == D("1000.00")
    k = key()
    with as_user(cashier):
        a = {"company_id": company.pk, "actor_id": cashier.pk, "from_account_id": acc.office.pk,
             "to_account_id": acc.bank.pk, "purpose": "x", "idempotency_key": k}
        first = services.create_transfer(amount=D("5"), **a)
        assert services.create_transfer(amount=D("5"), **a).pk == first.pk
        with pytest.raises(IdempotencyConflict):
            services.create_transfer(amount=D("6"), **a)


def test_advance_issue_and_return_move_reservation(company, ceo, users, acc):
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    fund(ceo, acc.office, "30000.00")
    req = uuid.uuid4()
    with as_user(ceo):
        services.create_reservation(company_id=company.pk, actor_id=ceo.pk, payment_request_id=req, currency="TJS",
                                    amount=D("30000.00"), funding_mode="FUNDED")
    t = mk_transfer(cashier, acc.office, acc.adv, "10000.00", kind="ADVANCE_ISSUE", payment_request_id=req)
    t = send(cashier, t)
    assert t.send_entry.operation_type == "ADV_ISSUE_SEND"
    # выдача под отчёт — не расход: деньги ушли из фонда, резерв уменьшен на ту же сумму
    assert Reservation.unscoped.get(payment_request_id=req).amount == D("20000.00")
    with as_user(ceo):
        snap = services.free_funds(company_id=company.pk, currency="TJS")
    assert (snap.total, snap.reserved_funded, snap.free) == (D("20000.00"), D("20000.00"), D("0.00"))
    t = confirm(accountant, t)
    assert t.receive_entry.operation_type == "ADV_ISSUE_RECEIVE" and bal(acc.adv) == D("10000.00")
    line = EntryLine.unscoped.get(entry=t.receive_entry, side="DEBIT")
    assert (line.account_code, line.employee_id, line.payment_request_id) == ("1100", acc.adv.employee_id, req)
    with as_user(ceo):
        assert not ledger_selectors.account_balance(company.pk, "5010").amount_by_currency  # расхода нет
    # оплата из подотчёта: Дт 1210 / Кт 1100
    cp = uuid.uuid4()
    with as_user(accountant):
        services.pay_from_account(company_id=company.pk, actor_id=accountant.pk, money_account_id=acc.adv.pk,
                                  amount=D("7000.00"), counterparty_id=cp, payment_request_id=req,
                                  operation_type="PAY_ACCOUNTABLE", entry_date=TODAY, idempotency_key=key())
    # возврат остатка кассиру восстанавливает резерв
    back = mk_transfer(accountant, acc.adv, acc.office, "3000.00", kind="ADVANCE_RETURN", payment_request_id=req)
    back = confirm(cashier, send(accountant, back))
    assert back.receive_entry.operation_type == "ADV_RETURN_RECEIVE"
    assert (bal(acc.adv), bal(acc.office)) == (D("0.00"), D("23000.00"))
    assert Reservation.unscoped.get(payment_request_id=req).amount == D("23000.00")
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "1210", counterparty_id=cp).amount_base == D("7000.00")
    assert_cache_matches_journal(company)


def test_pay_and_receive(company, ceo, users, acc):
    cashier = users["CASHIER"]
    cp, req = uuid.uuid4(), uuid.uuid4()
    with as_user(ceo):
        a = {"company_id": company.pk, "actor_id": ceo.pk, "money_account_id": acc.onhand.pk,
             "amount": D("900.00"), "operation_type": "CUST_ADVANCE", "entry_date": TODAY, "idempotency_key": key(),
             "credit_line": Line("2020", "CREDIT", D("900.00"), counterparty_id=cp, project_id=uuid.uuid4())}
        entry = services.receive_to_account(**a)
        assert services.receive_to_account(**a).pk == entry.pk  # идемпотентно
    assert entry.is_confidential and bal(acc.onhand) == D("900.00")  # аванс заказчика — не доход, счёт 2020
    assert entry.source_type == "" and entry.source_id is None  # без владельца — как раньше
    with as_user(ceo):  # возврат поставщика несёт признак заявки: при сторно вызывается обработчик владельца
        refund = services.receive_to_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.onhand.pk, amount=D("50.00"),
            operation_type="SUP_REFUND_CASH", entry_date=TODAY, idempotency_key=key(),
            credit_line=Line("1210", "CREDIT", D("50.00"), counterparty_id=cp, payment_request_id=req),
            source_type="payment_request", source_id=req)
    assert refund.source_type == "payment_request" and refund.source_id == req
    assert bal(acc.onhand) == D("950.00")
    fund(ceo, acc.office, "500.00")
    with as_user(cashier):
        a = {"company_id": company.pk, "actor_id": cashier.pk, "money_account_id": acc.office.pk,
             "counterparty_id": cp, "payment_request_id": req, "entry_date": TODAY}
        k = key()
        e1 = services.pay_from_account(amount=D("200.00"), operation_type="PAY_CASHIER", idempotency_key=k, **a)
        e2 = services.pay_from_account(amount=D("200.00"), operation_type="PAY_CASHIER", idempotency_key=k, **a)
        assert e1.pk == e2.pk and bal(acc.office) == D("300.00")  # повторная оплата с тем же ключом не проводится
        with pytest.raises(TreasuryError):
            services.pay_from_account(amount=D("1"), operation_type="PAY_BANK", idempotency_key=key(), **a)
        with pytest.raises(NotFound):  # домашняя касса для кассира не существует
            services.pay_from_account(amount=D("1"), operation_type="PAY_HOME", idempotency_key=key(),
                                      **{**a, "money_account_id": acc.home.pk})
        over = services.pay_from_account(amount=D("50.00"), operation_type="PAY_CASHIER", idempotency_key=key(),
                                         over_limit=True, description="вне платформы", **a)
        assert over.description.startswith("[СВЕРХ ЛИМИТА]")
    with as_user(users["ACCOUNTANT"]), pytest.raises(NotFound):  # чужая касса
        services.pay_from_account(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, amount=D("1"),
                                  money_account_id=acc.office.pk, counterparty_id=cp, payment_request_id=req,
                                  operation_type="PAY_CASHIER", entry_date=TODAY, idempotency_key=key())
    assert_cache_matches_journal(company)


# ------------------------------------------------------------------ T-28, T-29: резерв по фонду валюты

def test_t28_reservation_by_currency_fund(company, ceo, users, acc):
    fund(ceo, acc.home, "60000.00")
    fund(ceo, acc.office, "30000.00")
    fund(ceo, acc.bank, "10000.00")
    r1, r2, r3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    args = {"company_id": company.pk, "actor_id": ceo.pk, "currency": "TJS"}
    with as_user(ceo):
        res = services.create_reservation(payment_request_id=r1, amount=D("80000.00"), funding_mode="FUNDED", **args)
        assert services.create_reservation(payment_request_id=r1, amount=D("80000.00"), funding_mode="FUNDED",
                                           **args).pk == res.pk
        snap = services.free_funds(company_id=company.pk, currency="TJS")
        # пример из ТЗ §12: остаток 100 000, резерв 80 000, свободно 20 000
        assert (snap.total, snap.reserved_funded, snap.free, snap.unfunded) == (
            D("100000.00"), D("80000.00"), D("20000.00"), D("0.00"))
        assert services.has_sufficient_funds(company_id=company.pk, currency="TJS", amount=D("20000.00")) is True
        assert services.has_sufficient_funds(company_id=company.pk, currency="TJS", amount=D("20000.01")) is False
        with pytest.raises(InsufficientFreeFunds):
            services.create_reservation(payment_request_id=r2, amount=D("30000.00"), funding_mode="FUNDED", **args)
        # директор утверждает с будущим финансированием — не показывается как обеспеченное деньгами
        services.create_reservation(payment_request_id=r2, amount=D("30000.00"), funding_mode="FUTURE_FUNDING",
                                    **args)
        snap = services.free_funds(company_id=company.pk, currency="TJS")
        assert (snap.reserved_funded, snap.free, snap.unfunded) == (D("80000.00"), D("20000.00"), D("30000.00"))
        with pytest.raises(InvalidState):
            services.create_reservation(payment_request_id=r1, amount=D("1.00"), funding_mode="FUNDED", **args)
        # резерв по фонду валюты: USD-резерв не трогает TJS
        with pytest.raises(InsufficientFreeFunds):
            services.create_reservation(company_id=company.pk, actor_id=ceo.pk, payment_request_id=r3,
                                        currency="USD", amount=D("1.00"), funding_mode="FUNDED")
    # резервирование не меняет фактический денежный остаток и не создаёт проводок
    assert total_money(company) == D("100000.00")
    assert JournalEntry.unscoped.filter(company=company).count() == 3
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        with as_user(users[role]):
            with pytest.raises(Forbidden):
                services.free_funds(company_id=company.pk, currency="TJS")
            with pytest.raises(Forbidden):
                services.has_sufficient_funds(company_id=company.pk, currency="TJS", amount=D("1"))
            with pytest.raises(Forbidden):
                services.create_reservation(payment_request_id=uuid.uuid4(), amount=D("1"), funding_mode="FUNDED",
                                            **{**args, "actor_id": users[role].pk})


def test_t28_payment_consumes_reservation(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "30000.00")
    req = uuid.uuid4()
    with as_user(ceo):
        services.create_reservation(company_id=company.pk, actor_id=ceo.pk, payment_request_id=req, currency="TJS",
                                    amount=D("30000.00"), funding_mode="FUNDED")
    # частичные оплаты из ТЗ §13: 10 000 + 12 000 + 8 000
    for part, left in (("10000.00", "20000.00"), ("12000.00", "8000.00"), ("8000.00", "0.00")):
        with as_user(cashier):
            e = services.pay_from_account(company_id=company.pk, actor_id=cashier.pk, amount=D(part),
                                          money_account_id=acc.office.pk, counterparty_id=uuid.uuid4(),
                                          payment_request_id=req, operation_type="PAY_CASHIER", entry_date=TODAY,
                                          idempotency_key=key())
            r = services.consume_reservation(company_id=company.pk, actor_id=cashier.pk, payment_request_id=req,
                                             amount=D(part), reason="Оплата", entry_id=e.pk)
        assert r.amount == D(left)
        with as_user(ceo):  # резерв и остаток уменьшаются вместе: свободные средства не меняются
            assert services.free_funds(company_id=company.pk, currency="TJS").free == D("0.00")
    with as_user(cashier):  # оплата сверх утверждённого: резерв не уходит в минус
        r = services.consume_reservation(company_id=company.pk, actor_id=cashier.pk, payment_request_id=req,
                                         amount=D("500.00"), reason="Сверх лимита")
    assert r.amount == D("0.00") and ReservationEvent.unscoped.filter(reservation=r).count() == 4


def test_t29_release_and_restore_reservation(company, ceo, users, acc):
    fund(ceo, acc.office, "50000.00")
    req = uuid.uuid4()
    a = {"company_id": company.pk, "actor_id": ceo.pk, "payment_request_id": req}
    with as_user(ceo):
        services.create_reservation(currency="TJS", amount=D("40000.00"), funding_mode="FUNDED", **a)
        services.consume_reservation(amount=D("15000.00"), reason="Оплата", **a)
        r = services.restore_reservation(amount=D("5000.00"), reason="Возврат в кассу", **a)
        assert r.amount == D("30000.00")
        r = services.restore_reservation(amount=D("99999.00"), reason="Возврат больше утверждённого", **a)
        assert r.amount == D("40000.00")  # не выше утверждённой суммы
        assert services.free_funds(company_id=company.pk, currency="TJS").free == D("10000.00")
        r = services.release_reservation(reason="Заявка отменена", **a)
        assert (r.status, r.amount) == ("RELEASED", D("0.00")) and r.released_at is not None
        snap = services.free_funds(company_id=company.pk, currency="TJS")
        assert (snap.reserved_funded, snap.free) == (D("0.00"), D("50000.00"))  # неиспользованный резерв свободен
        assert services.release_reservation(reason="повтор", **a) is None
        assert services.consume_reservation(amount=D("1.00"), reason="после освобождения", **a) is None
        # после освобождения по той же заявке можно создать новый резерв (повторное утверждение)
        services.create_reservation(currency="TJS", amount=D("100.00"), funding_mode="FUNDED", **a)
    assert bal(acc.office) == D("50000.00")
    with pytest.raises(DatabaseError), transaction.atomic():  # история резерва неизменяема
        with connection.cursor() as cur:
            cur.execute("UPDATE treasury_reservation_event SET delta = 0")


# ------------------------------------------------------------------ T-17, T-18: обмен валют и курсовые разницы

def fx(user, src, dst, a_from, a_to, **kw):
    with as_user(user):
        return services.exchange_currency(company_id=user.company_id, actor_id=user.pk, from_account_id=src.pk,
                                          to_account_id=dst.pk, amount_from=D(a_from), amount_to=D(a_to),
                                          idempotency_key=kw.pop("k", None) or key(), **kw)


def test_t17_buy_currency_at_paid_amount(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "5000.00")
    k = key()
    x = fx(cashier, acc.office, acc.office_usd, "1100.00", "100.00", k=k)
    assert fx(cashier, acc.office, acc.office_usd, "1100.00", "100.00", k=k).pk == x.pk  # повтор не дублирует
    with pytest.raises(IdempotencyConflict):
        fx(cashier, acc.office, acc.office_usd, "1100.00", "101.00", k=k)
    assert x.entry.operation_type == "FX_BUY" and x.actual_rate == D("11.00000000")
    assert (x.realized_difference, x.carrying_base) == (D("0.00"), D("1100.00"))  # при покупке разницы нет
    assert (bal(acc.office), bal(acc.office_usd), bal(acc.office_usd, base=True)) == (
        D("3900.00"), D("100.00"), D("1100.00"))
    line = EntryLine.unscoped.get(entry=x.entry, side="DEBIT")
    assert (line.currency, line.amount, line.amount_base, line.fx_rate, line.fx_rate_source) == (
        "USD", D("100.00"), D("1100.00"), D("11.00000000"), "ACTUAL_DEAL")
    assert JournalEntry.unscoped.filter(company=company, operation_type="FX_BUY").count() == 1
    assert_cache_matches_journal(company)


def test_t17_exchange_validation_and_permissions(company, ceo, users, acc):
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    fund(ceo, acc.office, "5000.00")
    with pytest.raises(TreasuryError):
        fx(cashier, acc.office, acc.office, "10.00", "10.00")
    with pytest.raises(NotFound):
        fx(accountant, acc.office, acc.office_usd, "10.00", "1.00")  # чужие счета
    with pytest.raises(NotFound):
        fx(cashier, acc.office, acc.home_usd, "10.00", "1.00")  # домашняя касса для кассира не существует
    with pytest.raises(InsufficientFunds):
        fx(cashier, acc.office, acc.office_usd, "5000.01", "400.00")
    with pytest.raises(InsufficientFunds):
        fx(cashier, acc.office_usd, acc.office, "1.00", "11.00")  # валюты ещё нет
    x = fx(ceo, acc.office, acc.home_usd, "1100.00", "100.00")  # директор — в пределах своих полномочий
    assert x.is_confidential and x.entry.is_confidential
    assert bal(acc.office) == D("3900.00")


def test_t18_realized_fx_difference_by_average_carrying_cost(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "10000.00")
    fund(ceo, acc.office_usd, "100.00", fx_rate=D("10.00"))  # 100 USD по 10.00 = 1000 TJS
    fx(cashier, acc.office, acc.office_usd, "1100.00", "100.00")  # ещё 100 USD по 11.00
    assert (bal(acc.office_usd), bal(acc.office_usd, base=True)) == (D("200.00"), D("2100.00"))  # средняя 10.50
    # продажа 50 USD за 540 TJS: балансовая стоимость 525, доход 15 → 4030
    gain = fx(cashier, acc.office_usd, acc.office, "50.00", "540.00")
    assert (gain.entry.operation_type, gain.carrying_base, gain.realized_difference) == (
        "FX_SELL", D("525.00"), D("15.00"))
    # продажа 50 USD за 500 TJS: балансовая стоимость 525, убыток 25 → 6050; комиссия 5 TJS → 6040
    loss = fx(cashier, acc.office_usd, acc.office, "50.00", "500.00", fee=D("5.00"), fee_currency="TJS")
    assert (loss.carrying_base, loss.realized_difference) == (D("525.00"), D("-25.00"))
    assert loss.fee_entry.operation_type == "FX_FEE"
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "4030").amount_base == D("15.00")
        assert ledger_selectors.account_balance(company.pk, "6050").amount_base == D("25.00")
        assert ledger_selectors.account_balance(company.pk, "6040").amount_base == D("5.00")
        tb = ledger_selectors.trial_balance(company.pk)
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)
    assert (bal(acc.office_usd), bal(acc.office_usd, base=True)) == (D("100.00"), D("1050.00"))
    assert bal(acc.office) == D("10000.00") - D("1100.00") + D("540.00") + D("500.00") - D("5.00")
    # продажа всего остатка списывает всю балансовую стоимость без копеечного хвоста
    fx(cashier, acc.office_usd, acc.office, "100.00", "1050.00")
    assert (bal(acc.office_usd), bal(acc.office_usd, base=True)) == (D("0.00"), D("0.00"))
    with as_user(cashier):
        q = services.quote_exchange(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                    to_account_id=acc.office_usd.pk, amount_from=D("109.00"), amount_to=D("10.00"))
    assert q["actual_rate"] == D("10.90000000") and q["reference_rate"] is None
    assert_cache_matches_journal(company)


# ------------------------------------------------------------------ T-08: ежедневная сверка кассы

def test_cash_reconciliation_matched_closes_day(company, ceo, users, acc):
    cashier = users["CASHIER"]
    yesterday = TODAY - dt.timedelta(days=1)
    with as_user(ceo):
        services.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk,
                                     amount=D("1000.00"), entry_date=yesterday, idempotency_key=key())
    with as_user(cashier):
        services.pay_from_account(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                  amount=D("300.00"), counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(),
                                  operation_type="PAY_CASHIER", entry_date=TODAY, idempotency_key=key())
    t = send(cashier, mk_transfer(cashier, acc.office, acc.bank, "200.00"))
    with as_user(cashier):
        p = services.reconciliation_preview(company_id=company.pk, actor_id=cashier.pk,
                                            money_account_id=acc.office.pk, day=TODAY)
        assert (p["opening"], p["paid"], p["issued"], p["received"], p["calculated"]) == (
            D("1000.00"), D("300.00"), D("200.00"), D("0.00"), D("500.00"))
        k = key()
        a = {"company_id": company.pk, "actor_id": cashier.pk, "money_account_id": acc.office.pk, "day": TODAY}
        rec = services.reconcile_cash(actual=D("500.00"), idempotency_key=k, **a)
        assert services.reconcile_cash(actual=D("500.00"), idempotency_key=k, **a).pk == rec.pk
        with pytest.raises(AlreadyReconciled):
            services.reconcile_cash(actual=D("500.00"), idempotency_key=key(), **a)
    assert (rec.status, rec.difference) == ("MATCHED", D("0.00"))
    acc.office.refresh_from_db()
    assert acc.office.last_reconciled_at is not None
    with as_user(cashier), pytest.raises(PeriodClosed):  # день по кассе закрыт
        services.pay_from_account(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                  amount=D("1.00"), counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(),
                                  operation_type="PAY_CASHIER", entry_date=TODAY, idempotency_key=key())
    confirm(users["ACCOUNTANT"], t)  # другой счёт закрытием дня кассы не затронут
    assert bal(acc.bank) == D("200.00")


def test_cash_reconciliation_discrepancy_is_not_auto_fixed(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "1000.00")
    entries = JournalEntry.unscoped.filter(company=company).count()
    with as_user(cashier):
        rec = services.reconcile_cash(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                      day=TODAY, actual=D("990.00"), idempotency_key=key(),
                                      explanation="Не хватает 10")
        with pytest.raises(NotFound):  # домашнюю кассу сверяет только директор
            services.reconcile_cash(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.home.pk,
                                    day=TODAY, actual=D("0.00"), idempotency_key=key())
    assert (rec.status, rec.calculated, rec.actual, rec.difference) == (
        "DISCREPANCY", D("1000.00"), D("990.00"), D("-10.00"))
    assert bal(acc.office) == D("1000.00")  # остаток не исправлен
    assert JournalEntry.unscoped.filter(company=company).count() == entries  # проводок нет
    acc.office.refresh_from_db()
    assert acc.office.last_reconciled_at is None
    with as_user(users["ACCOUNTANT"]), pytest.raises(NotFound):
        services.reconcile_cash(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, day=TODAY,
                                money_account_id=acc.office.pk, actual=D("1000.00"), idempotency_key=key())
    with as_user(ceo):
        home = services.reconcile_cash(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home.pk,
                                       day=TODAY, actual=D("0.00"), idempotency_key=key())
    assert home.status == "MATCHED" and home.is_confidential


# ------------------------------------------------------------------ T-10: RLS под ролью приложения

def test_rls_hides_confidential_treasury_rows(company, ceo, users, acc, other_company, other_ceo):
    fund(ceo, acc.home, "2000.00")
    fund(ceo, acc.onhand, "1000.00")
    with as_user(ceo):
        instant = services.instant_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.onhand.pk,
                                            to_account_id=acc.home.pk, amount=D("10.00"), purpose="x",
                                            idempotency_key=key())
        services.reconcile_cash(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home.pk, day=TODAY,
                                actual=D("2010.00"), idempotency_key=key())
    def count(table, where="true"):
        with connection.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table} WHERE {where}")
            return cur.fetchone()[0]

    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        with rls_context(company.pk, users[role].pk, role):
            assert count("treasury_money_account", "kind IN ('HOME_CASH','CEO_ON_HAND')") == 0
            assert count("treasury_money_account") == 4  # офис TJS/USD, банк, подотчёт
            assert count("treasury_money_account_balance") == 4
            assert count("treasury_transfer") == 0
            assert count("treasury_cash_reconciliation") == 0
            assert count("ledger_entry_line", "account_code IN ('1005','1010')") == 0
            assert MoneyAccount.unscoped.filter(pk=acc.home.pk).first() is None
            assert Transfer.unscoped.filter(pk=instant.pk).first() is None
    with rls_context(company.pk, ceo.pk, "CEO"):
        assert count("treasury_money_account") == 7 and count("treasury_transfer") == 1
    with rls_context(other_company.pk, other_ceo.pk, "CEO"):
        for table in ("treasury_money_account", "treasury_money_account_balance", "treasury_transfer",
                      "treasury_reservation", "treasury_cash_reconciliation", "treasury_fx_exchange"):
            assert count(table) == 0


def test_full_cycle_under_app_role(company, ceo, users, acc):
    """Команды работают под ролью fin_app с RLS: директор отправляет из домашней кассы, кассир получает."""
    cashier = users["CASHIER"]
    with rls_context(company.pk, ceo.pk, "CEO"):
        services.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home.pk,
                                     amount=D("2000.00"), entry_date=TODAY, idempotency_key=key())
        t = services.create_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home.pk,
                                     to_account_id=acc.office.pk, amount=D("500.00"), purpose="В офис",
                                     idempotency_key=key())
        services.send_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, idempotency_key=key())
    with rls_context(company.pk, cashier.pk, "CASHIER"):
        got = services.confirm_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                        received_amount=D("500.00"), idempotency_key=key())
        assert got.status == "RECEIVED"
        assert selectors.transfer_party(selectors.get_transfer(company.pk, cashier.pk, t.pk), "from") == {
            "display": "Генеральный директор"}
        assert [a.kind for a in selectors.visible_accounts(company.pk, cashier.pk)] == ["OFFICE_CASH", "OFFICE_CASH"]
        # кассир платит и передаёт директору
        services.pay_from_account(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                  amount=D("100.00"), counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(),
                                  operation_type="PAY_CASHIER", entry_date=TODAY, idempotency_key=key())
        back = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                        amount=D("150.00"), purpose="Директору", to_ceo=True, idempotency_key=key())
        services.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=back.pk,
                                idempotency_key=key())
    with rls_context(company.pk, ceo.pk, "CEO"):
        services.confirm_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=back.pk,
                                  received_amount=D("150.00"), idempotency_key=key(), to_account_id=acc.onhand.pk)
    assert (bal(acc.home), bal(acc.office), bal(acc.onhand), transit(company)) == (
        D("1500.00"), D("250.00"), D("150.00"), D("0.00"))
    assert_cache_matches_journal(company)


def test_d10_hidden_transfers_do_not_consume_public_numbers(company, ceo, users, acc):
    """D-10: по номерам своих передач кассир не вычислит число скрытых передач директора между ними."""
    fund(ceo, acc.office, "1000.00")
    fund(ceo, acc.home, "1000.00")
    first = mk_transfer(users["CASHIER"], acc.office, acc.bank, "10.00")
    with as_user(ceo):
        for _ in range(4):
            hidden = services.instant_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home.pk,
                                               to_account_id=acc.onhand.pk, amount=D("1.00"), purpose="",
                                               idempotency_key=key())
    second = mk_transfer(users["CASHIER"], acc.office, acc.bank, "10.00")
    assert second.number - first.number == 1
    assert hidden.is_confidential and hidden.number > 1_000_000_000


@pytest.mark.parametrize("table", ["treasury_money_account", "treasury_money_account_balance", "treasury_transfer",
                                   "treasury_reservation"])
def test_d16_app_role_cannot_delete_treasury_rows(company, table):
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT has_table_privilege('fin_app', %s, 'DELETE')", [table])
        assert cur.fetchone()[0] is False


def test_d17_transfer_row_hides_confidential_account_ids_at_db_level(company, ceo, users, acc):
    """D-17: в строке передачи нет id счёта 1005 / домашней кассы; скрытая сторона лежит в таблице «только CEO»."""
    cashier = users["CASHIER"]
    fund(ceo, acc.onhand, "500.00")
    fund(ceo, acc.office, "500.00")
    out = confirm(cashier, send(ceo, mk_transfer(ceo, acc.onhand, acc.office, "200.00")))  # 1005 → офис
    back = confirm(ceo, send(cashier, mk_transfer(cashier, acc.office, None, "100.00", to_ceo=True)),
                   to_account_id=acc.home.pk)  # офис → домашняя касса
    with as_user(ceo):
        inst = services.instant_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.onhand.pk,
                                         to_account_id=acc.home.pk, amount=D("50.00"), purpose="x",
                                         idempotency_key=key())
    assert (out.from_account_id, out.source_account_id, out.to_account_id) == (None, acc.onhand.pk, acc.office.pk)
    assert (back.to_account_id, back.target_account_id) == (None, acc.home.pk)
    assert (inst.from_account_id, inst.to_account_id) == (None, None)
    assert (bal(acc.onhand), bal(acc.office), bal(acc.home)) == (D("250.00"), D("600.00"), D("150.00"))
    hidden = {str(a.pk) for a in (acc.onhand, acc.home, acc.home_usd)}
    with rls_context(company.pk, user_id=cashier.pk, role="CASHIER"), connection.cursor() as cur:
        cur.execute("SELECT from_account_id, to_account_id FROM treasury_transfer")
        rows = cur.fetchall()
        cur.execute("SELECT count(*) FROM treasury_transfer_hidden_side")
        hidden_rows = cur.fetchone()[0]
    assert len(rows) == 2  # кассир видит обе свои передачи, мгновенную передачу директора — нет
    assert not {str(v) for row in rows for v in row if v is not None} & hidden
    assert hidden_rows == 0
    with rls_context(company.pk, user_id=ceo.pk, role="CEO"), connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM treasury_transfer_hidden_side")
        assert cur.fetchone()[0] == 3
    with rls_context(company.pk, user_id=cashier.pk, role="CASHIER"), pytest.raises(DatabaseError), \
            transaction.atomic(), connection.cursor() as cur:  # и записать скрытую сторону не-CEO не может
        cur.execute("INSERT INTO treasury_transfer_hidden_side (id, company_id, transfer_id, to_account_id) "
                    "VALUES (gen_random_uuid(), %s, %s, %s)", [company.pk, out.pk, acc.office.pk])


def test_receive_with_extra_credit_lines_is_one_entry(company, ceo, users, acc):
    """Поступление сверх дебиторки: одна проводка Дт деньги / Кт 1200 + Кт 2020, как в матрице проводок."""
    cp, proj = uuid.uuid4(), uuid.uuid4()
    with as_user(ceo):
        a = {"company_id": company.pk, "actor_id": ceo.pk, "money_account_id": acc.bank.pk,
             "amount": D("1000.00"), "operation_type": "CUST_PAYMENT", "entry_date": TODAY, "idempotency_key": key(),
             "credit_line": Line("1200", "CREDIT", D("600.00"), counterparty_id=cp, project_id=proj),
             "extra_credit_lines": [Line("2020", "CREDIT", D("400.00"), counterparty_id=cp, project_id=proj)]}
        entry = services.receive_to_account(**a)
        assert services.receive_to_account(**a).pk == entry.pk
        lines = {(ln.account_code, ln.side): ln.amount_base for ln in EntryLine.unscoped.filter(entry=entry)}
        assert lines == {("1030", "DEBIT"): D("1000.00"), ("1200", "CREDIT"): D("600.00"),
                         ("2020", "CREDIT"): D("400.00")}
        assert bal(acc.bank) == D("1000.00")
        with pytest.raises(InvalidLine):  # сумма кредитовых строк не равна поступлению
            services.receive_to_account(**{**a, "idempotency_key": key(), "amount": D("900.00")})
        with pytest.raises(InvalidLine):  # дополнительная строка не кредитовая
            services.receive_to_account(**{**a, "idempotency_key": key(), "extra_credit_lines": [
                Line("2020", "DEBIT", D("400.00"), counterparty_id=cp, project_id=proj)]})
    assert bal(acc.bank) == D("1000.00")


def test_receive_in_currency_with_extra_lines_balances_in_base(company, ceo, users, acc):
    cp, proj = uuid.uuid4(), uuid.uuid4()
    with as_user(ceo):
        entry = services.receive_to_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk, amount=D("100.01"),
            operation_type="CUST_PAYMENT", entry_date=TODAY, idempotency_key=key(),
            credit_line=Line("1200", "CREDIT", D("33.34"), "USD", fx_rate=D("10.93330000"), fx_rate_source="MANUAL",
                             counterparty_id=cp, project_id=proj),
            extra_credit_lines=[Line("2020", "CREDIT", D("66.67"), "USD", counterparty_id=cp, project_id=proj)])
        rows = list(EntryLine.unscoped.filter(entry=entry))
    debit = sum(r.amount_base for r in rows if r.side == "DEBIT")
    credit = sum(r.amount_base for r in rows if r.side == "CREDIT")
    assert debit == credit == D("1093.44")
    assert bal(acc.home_usd) == D("100.01") and bal(acc.home_usd, base=True) == D("1093.44")


@pytest.mark.parametrize("rate, fx", [(D("11.00000000"), ("4030", "CREDIT", D("50.00"))),
                                      (D("10.00000000"), ("6050", "DEBIT", D("50.00"))),
                                      (D("10.50000000"), None)])
def test_receive_settle_at_rate_books_realized_fx_difference(company, ceo, users, acc, rate, fx):
    """R2: оплата валютной дебиторки — деньги по курсу дня, Кт 1200 по балансовой стоимости, разница 4030/6050."""
    cp, proj = uuid.uuid4(), uuid.uuid4()
    with as_user(ceo):
        a = {"company_id": company.pk, "actor_id": ceo.pk, "money_account_id": acc.home_usd.pk, "amount": D("100.00"),
             "operation_type": "CUST_PAYMENT", "entry_date": TODAY, "idempotency_key": key(),
             "credit_line": Line("1200", "CREDIT", D("100.00"), "USD", amount_base=D("1050.00"), fx_rate=rate,
                                 fx_rate_source="MANUAL", counterparty_id=cp, project_id=proj),
             "settle_at_rate": True, "fx_analytics": {"counterparty_id": cp, "project_id": proj}}
        entry = services.receive_to_account(**a)
        assert services.receive_to_account(**a).pk == entry.pk  # идемпотентно
        lines = {(ln.account_code, ln.side): ln for ln in EntryLine.unscoped.filter(entry=entry)}
        debit = lines[(acc.home_usd.ledger_code, "DEBIT")]
        assert debit.amount_base == D("100.00") * rate and debit.fx_rate == rate
        assert lines[("1200", "CREDIT")].amount_base == D("1050.00")
        others = {k: v for k, v in lines.items() if k[0] in ("4030", "6050")}
        if fx is None:
            assert not others
        else:
            (k, ln), = others.items()
            assert (k[0], k[1], ln.amount_base) == fx and ln.counterparty_id == cp and ln.project_id == proj
        deb = sum(ln.amount_base for ln in lines.values() if ln.side == "DEBIT")
        assert deb == sum(ln.amount_base for ln in lines.values() if ln.side == "CREDIT")
        with pytest.raises(InvalidLine):  # без балансовой стоимости погашать по курсу нельзя
            services.receive_to_account(**{**a, "idempotency_key": key(),
                                           "credit_line": Line("1200", "CREDIT", D("100.00"), "USD", fx_rate=rate)})


def test_receive_settle_at_rate_in_base_currency_is_unchanged(company, ceo, users, acc):
    with as_user(ceo):
        entry = services.receive_to_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.bank.pk, amount=D("500.00"),
            operation_type="CUST_PAYMENT", entry_date=TODAY, idempotency_key=key(),
            credit_line=Line("1200", "CREDIT", D("500.00"), counterparty_id=uuid.uuid4(), project_id=uuid.uuid4()),
            settle_at_rate=True)
        codes = sorted((ln.account_code, ln.amount_base) for ln in EntryLine.unscoped.filter(entry=entry))
    assert codes == [("1030", D("500.00")), ("1200", D("500.00"))]

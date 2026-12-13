"""Независимая проверка казначейства (apps.treasury, AGENT-02): остатки = книга, нет двойного учёта,
резерв не деньги, конкурентные операции. Источник требований: ТЗ §7–§9, §12, §16, §24; канон §1, §9.1; решение №6.

Тесты автора модуля не используются. Все суммы и названия вымышленные.
"""

import threading
import uuid
from decimal import Decimal

import pytest
from backend_fixtures import make_company, make_user
from django.db import connection, connections, transaction
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from security.world import adjust, as_user, build_treasury_world, tkey

from apps.core.context import company_context
from apps.ledger import exceptions as lex
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, business_today, reverse_entry
from apps.treasury import exceptions as tex
from apps.treasury import services as tr
from apps.treasury.models import MoneyAccount, MoneyAccountBalance, Reservation, Transfer
from conftest import use_default_company

D = Decimal
ZERO = D("0.00")
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


# ---------------------------------------------------------------- помощники

def bal(acc, base=False):
    row = MoneyAccountBalance.unscoped.get(money_account_id=acc.pk)
    return row.balance_base if base else row.balance


def ledger_sum(company_id, field="amount", **flt):
    qs = EntryLine.unscoped.filter(company_id=company_id, **flt)
    d = qs.filter(side="DEBIT").aggregate(s=Sum(field))["s"] or ZERO
    c = qs.filter(side="CREDIT").aggregate(s=Sum(field))["s"] or ZERO
    return d - c


def transit(company_id, currency="TJS"):
    return MoneyAccount.unscoped.filter(company_id=company_id, kind="TRANSIT", currency=currency).first()


def assert_books_consistent(company_id):
    """Главные инварианты: кэш остатков = главная книга; книга сбалансирована; отрицательных остатков нет."""
    for acc in MoneyAccount.unscoped.filter(company_id=company_id):
        row = MoneyAccountBalance.unscoped.get(money_account_id=acc.pk)
        flt = {"money_account_id": acc.pk, "account_code": acc.ledger_code}
        assert row.balance == ledger_sum(company_id, **flt), f"остаток ≠ книга: {acc.kind} {acc.currency}"
        assert row.balance_base == ledger_sum(company_id, "amount_base", **flt), f"эквивалент ≠ книга: {acc.kind}"
        assert row.balance >= 0 and row.balance_base >= 0, f"отрицательный остаток: {acc.kind}"
        if row.balance == 0:
            assert row.balance_base == 0, f"нулевой остаток с ненулевым эквивалентом: {acc.kind} {acc.currency}"
    # денежные строки без привязки к счёту недопустимы: иначе остаток книги и касс разойдётся
    assert not EntryLine.unscoped.filter(
        company_id=company_id, account_code__in=["1005", "1010", "1020", "1030", "1040", "1100"],
        money_account_id__isnull=True,
    ).exists()
    for code in ("1005", "1010", "1020", "1030", "1040", "1100"):
        for currency in ("TJS", "USD"):
            by_accounts = MoneyAccountBalance.unscoped.filter(
                company_id=company_id, money_account__ledger_code=code, money_account__currency=currency
            ).aggregate(s=Sum("balance"))["s"] or ZERO
            assert by_accounts == ledger_sum(company_id, account_code=code, currency=currency), (code, currency)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_entry_line WHERE company_id=%s GROUP BY entry_id "
            "HAVING sum(CASE side WHEN 'DEBIT' THEN amount_base ELSE -amount_base END) <> 0) q",
            [company_id],
        )
        assert cur.fetchone()[0] == 0, "есть несбалансированные проводки"


def money_total(company_id, currency="TJS"):
    """Все деньги компании в валюте, включая деньги в пути и подотчёт."""
    return MoneyAccountBalance.unscoped.filter(
        company_id=company_id, money_account__currency=currency
    ).aggregate(s=Sum("balance"))["s"] or ZERO


def expected_transit(company_id, currency="TJS"):
    total = ZERO
    for t in Transfer.unscoped.filter(company_id=company_id, currency=currency):
        if t.status == "AWAITING_CONFIRMATION":
            total += t.amount
        elif t.status == "DISCREPANCY" and not t.discrepancy_resolution:
            total += t.amount - t.received_amount
    return total


def new_transfer(actor, src, dst, amount, send=True):
    with as_user(actor):
        t = tr.create_transfer(company_id=actor.company_id, actor_id=actor.pk, from_account_id=src.pk,
                               to_account_id=dst.pk, amount=D(amount), purpose="QA", idempotency_key=tkey())
        if send:
            t = tr.send_transfer(company_id=actor.company_id, actor_id=actor.pk, transfer_id=t.pk,
                                 idempotency_key=tkey())
    return t


def confirm(actor, t, amount=None, key=None):
    with as_user(actor):
        return tr.confirm_transfer(company_id=actor.company_id, actor_id=actor.pk, transfer_id=t.pk,
                                   received_amount=t.amount if amount is None else D(amount),
                                   idempotency_key=key or tkey())


def pay(actor, acc, amount, op="PAY_CASHIER"):
    with as_user(actor):
        return tr.pay_from_account(company_id=actor.company_id, actor_id=actor.pk, money_account_id=acc.pk,
                                   amount=D(amount), counterparty_id=uuid.uuid4(), payment_request_id=None,
                                   operation_type=op, entry_date=business_today(), idempotency_key=tkey())


@pytest.fixture
def w(company, users):
    return build_treasury_world(company, users, with_transfers=False)


# ---------------------------------------------------------------- случайные последовательности операций

OPS = st.lists(
    st.tuples(
        st.sampled_from(["to_bank", "to_bank_partial", "to_bank_pending", "from_ceo", "instant", "pay", "pay_bank",
                         "fx_sell", "fx_buy", "reserve", "release", "receive", "resolve_return", "resolve_loss"]),
        st.decimals(min_value=D("0.01"), max_value=D("4000.00"), places=2),
    ),
    min_size=3,
    max_size=14,
)


@pytest.mark.django_db
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=OPS)
def test_random_operation_sequences_keep_books_consistent(db, ops):
    """После любой последовательности операций: остатки касс = сальдо счетов книги, всё сбалансировано,
    деньги в пути = неподтверждённые передачи, общая сумма денег меняется только на внешние потоки."""
    company = make_company(f"ООО «Свойство-{uuid.uuid4().hex[:8]}»")
    use_default_company(company)
    users = {r: make_user(company, r) for r in ROLES}
    ceo, cashier, accountant = users["CEO"], users["CASHIER"], users["ACCOUNTANT"]
    wd = build_treasury_world(company, users, with_transfers=False)
    cid = company.pk
    exp_tjs, exp_usd = money_total(cid, "TJS"), money_total(cid, "USD")
    reserved_requests, allowed = [], (lex.InsufficientFunds, tex.InsufficientFreeFunds)

    for op, amount in ops:
        try:
            with transaction.atomic():
                if op in ("to_bank", "to_bank_partial", "to_bank_pending"):
                    t = new_transfer(cashier, wd["office"], wd["bank"], amount)
                    if op == "to_bank":
                        confirm(accountant, t)
                    elif op == "to_bank_partial" and amount > D("0.01"):
                        confirm(accountant, t, (amount / 2).quantize(D("0.01")))
                elif op == "from_ceo":
                    confirm(cashier, new_transfer(ceo, wd["onhand"], wd["office"], amount))
                elif op == "instant":
                    with as_user(ceo):
                        tr.instant_transfer(company_id=cid, actor_id=ceo.pk, from_account_id=wd["home"].pk,
                                            to_account_id=wd["onhand"].pk, amount=amount, purpose="QA",
                                            idempotency_key=tkey())
                elif op == "pay":
                    pay(cashier, wd["office"], amount)
                    exp_tjs -= amount
                elif op == "pay_bank":
                    pay(accountant, wd["bank"], amount, "PAY_BANK")
                    exp_tjs -= amount
                elif op == "fx_sell":
                    usd = (amount / 40).quantize(D("0.01")) or D("0.01")
                    tjs = (usd * D("10.83")).quantize(D("0.01"))
                    with as_user(cashier):
                        tr.exchange_currency(company_id=cid, actor_id=cashier.pk, from_account_id=wd["office_usd"].pk,
                                             to_account_id=wd["office"].pk, amount_from=usd, amount_to=tjs,
                                             idempotency_key=tkey())
                    exp_tjs, exp_usd = exp_tjs + tjs, exp_usd - usd
                elif op == "fx_buy":
                    usd = (amount / D("10.97")).quantize(D("0.01")) or D("0.01")
                    with as_user(cashier):
                        tr.exchange_currency(company_id=cid, actor_id=cashier.pk, from_account_id=wd["office"].pk,
                                             to_account_id=wd["office_usd"].pk, amount_from=amount, amount_to=usd,
                                             idempotency_key=tkey())
                    exp_tjs, exp_usd = exp_tjs - amount, exp_usd + usd
                elif op == "reserve":
                    rid = uuid.uuid4()
                    with as_user(ceo):
                        tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=rid,
                                              currency="TJS", amount=amount, funding_mode="FUNDED")
                    reserved_requests.append(rid)
                elif op == "release" and reserved_requests:
                    with as_user(ceo):
                        tr.release_reservation(company_id=cid, actor_id=ceo.pk,
                                               payment_request_id=reserved_requests.pop(), reason="QA: отмена")
                elif op == "receive":
                    with as_user(ceo):
                        tr.receive_to_account(
                            company_id=cid, actor_id=ceo.pk, money_account_id=wd["onhand"].pk, amount=amount,
                            credit_line=Line("2020", "CREDIT", amount, counterparty_id=uuid.uuid4(),
                                             project_id=uuid.uuid4()),
                            operation_type="CUST_ADVANCE", entry_date=business_today(), idempotency_key=tkey())
                    exp_tjs += amount
                elif op in ("resolve_return", "resolve_loss"):
                    t = Transfer.unscoped.filter(company_id=cid, status="DISCREPANCY",
                                                 discrepancy_resolution="").first()
                    if t is not None:
                        resolution = "RETURN" if op == "resolve_return" else "LOSS"
                        adjust(company, ceo, "transfer", t.pk, corrected={"resolution": resolution})
                        if resolution == "LOSS":
                            exp_tjs -= t.amount - t.received_amount
        except allowed:
            pass  # нехватка денег — допустимый отказ; транзакция операции откатилась целиком

        assert_books_consistent(cid)
        assert money_total(cid, "TJS") == exp_tjs, f"после {op}: сумма денег изменилась не на внешний поток"
        assert money_total(cid, "USD") == exp_usd
        tra = transit(cid)
        assert (bal(tra) if tra else ZERO) == expected_transit(cid), f"после {op}: деньги в пути ≠ открытые передачи"
        with as_user(ceo):
            snap = tr.free_funds(company_id=cid, currency="TJS")
        funded = Reservation.unscoped.filter(company_id=cid, status="ACTIVE", funding_mode="FUNDED").aggregate(
            s=Sum("amount"))["s"] or ZERO
        fund = sum((bal(wd[k]) for k in ("onhand", "home", "office", "bank")), ZERO)
        assert (snap.total, snap.reserved_funded, snap.free) == (fund, funded, fund - funded)


# ---------------------------------------------------------------- передачи: деньги не в двух местах сразу

@pytest.mark.django_db
def test_transfer_money_is_never_in_two_places(company, users, w):
    cashier, accountant, cid = users["CASHIER"], users["ACCOUNTANT"], company.pk
    total = money_total(cid)
    entries = JournalEntry.unscoped.filter(company_id=cid).count()

    t = new_transfer(cashier, w["office"], w["bank"], "1500.00", send=False)
    assert (bal(w["office"]), bal(w["bank"])) == (D("10000.00"), D("20000.00"))  # CREATED: проводок нет
    assert JournalEntry.unscoped.filter(company_id=cid).count() == entries

    with as_user(cashier):
        key = tkey()
        t = tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=key)
        assert t.status == "AWAITING_CONFIRMATION"
        # повтор отправки (тот же и другой ключ) не создаёт второй проводки
        tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=key)
        with pytest.raises(tex.InvalidState):
            tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=tkey())
    assert (bal(w["office"]), bal(transit(cid)), bal(w["bank"])) == (D("8500.00"), D("1500.00"), D("20000.00"))
    assert money_total(cid) == total

    key = tkey()
    confirm(accountant, t, key=key)
    confirm(accountant, t, key=key)
    with pytest.raises(tex.InvalidState):
        confirm(accountant, t)
    assert (bal(w["office"]), bal(transit(cid)), bal(w["bank"])) == (D("8500.00"), ZERO, D("21500.00"))
    assert money_total(cid) == total

    lines = EntryLine.unscoped.filter(company_id=cid, account_code="1040", entry__source_id=t.pk)
    assert sorted(lines.values_list("side", "amount")) == [("CREDIT", D("1500.00")), ("DEBIT", D("1500.00"))]
    assert JournalEntry.unscoped.filter(company_id=cid, source_id=t.pk).count() == 2
    # перемещение не расход: счета доходов и расходов не затронуты
    assert not EntryLine.unscoped.filter(company_id=cid, entry__source_id=t.pk).exclude(
        account_code__in=["1020", "1030", "1040"]).exists()
    assert_books_consistent(cid)


@pytest.mark.django_db
def test_transfer_roles_sender_sends_receiver_confirms(company, users, w):
    """ТЗ §9: передачу подтверждают обе стороны; отправитель не подтверждает получение собственной передачи."""
    ceo, cashier, accountant, cid = users["CEO"], users["CASHIER"], users["ACCOUNTANT"], company.pk
    t = new_transfer(cashier, w["office"], w["bank"], "100.00", send=False)
    for actor in (accountant, ceo):
        with as_user(actor), pytest.raises(tex.Forbidden):
            tr.send_transfer(company_id=cid, actor_id=actor.pk, transfer_id=t.pk, idempotency_key=tkey())
    with as_user(cashier):
        t = tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=tkey())
    for actor in (cashier, ceo):
        with pytest.raises(tex.Forbidden):
            confirm(actor, t)
    with as_user(cashier), pytest.raises(tex.InvalidState):  # после отправки отмены нет
        tr.cancel_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk)
    with pytest.raises(lex.LedgerError):
        confirm(accountant, t, "100.01")  # больше отправленного
    assert bal(w["bank"]) == D("20000.00") and bal(transit(cid)) == D("100.00")
    # посторонний (заявитель) передачу не видит вовсе
    outsider = users["REQUESTER"]
    with as_user(outsider), pytest.raises(tex.NotFound):
        tr.confirm_transfer(company_id=cid, actor_id=outsider.pk, transfer_id=t.pk, received_amount=D("100.00"),
                            idempotency_key=tkey())


@pytest.mark.django_db
def test_partial_receipt_keeps_difference_in_transit_until_ceo_decides(company, users, w):
    ceo, cashier, accountant, cid = users["CEO"], users["CASHIER"], users["ACCOUNTANT"], company.pk
    total = money_total(cid)
    t = confirm(accountant, new_transfer(cashier, w["office"], w["bank"], "1000.00"), "940.00")
    assert t.status == "DISCREPANCY"
    assert (bal(w["office"]), bal(w["bank"]), bal(transit(cid))) == (D("9000.00"), D("20940.00"), D("60.00"))
    assert money_total(cid) == total  # расхождение не исправляется автоматически и не списывается
    assert not EntryLine.unscoped.filter(company_id=cid, account_code="6090").exists()
    for actor in (cashier, accountant):
        with as_user(actor), pytest.raises(lex.LedgerError):
            tr.resolve_discrepancy(company_id=cid, actor_id=actor.pk, transfer_id=t.pk, resolution="LOSS",
                                   adjustment_id=uuid.uuid4(), idempotency_key=tkey(), reason="сам решил")
    with as_user(ceo):
        for bad in ({"adjustment_id": None, "reason": "x"}, {"adjustment_id": uuid.uuid4(), "reason": " "}):
            with pytest.raises(lex.LedgerError):
                tr.resolve_discrepancy(company_id=cid, actor_id=ceo.pk, transfer_id=t.pk, resolution="LOSS",
                                       idempotency_key=tkey(), **bad)
        with pytest.raises(lex.LedgerError):  # выдуманная (не утверждённая) корректировка
            tr.resolve_discrepancy(company_id=cid, actor_id=ceo.pk, transfer_id=t.pk, resolution="LOSS",
                                   adjustment_id=uuid.uuid4(), idempotency_key=tkey(), reason="утрата при перевозке")
    assert bal(transit(cid)) == D("60.00")
    done = adjust(company, ceo, "transfer", t.pk, reason="утрата при перевозке", corrected={"resolution": "LOSS"},
                  requester=cashier)
    assert done.status == "POSTED" and done.requested_by_id == cashier.pk and done.decided_by_id == ceo.pk
    assert bal(transit(cid)) == ZERO and money_total(cid) == total - D("60.00")
    assert ledger_sum(cid, account_code="6090") == D("60.00")
    assert_books_consistent(cid)


@pytest.mark.django_db
def test_ceo_on_hand_to_home_is_instant_and_ceo_only(company, users, w):
    """Решение №5: 1005 ↔ 1010 — одно действие CEO, без 1040; для остальных действия не существует."""
    ceo, cid = users["CEO"], company.pk
    before = JournalEntry.unscoped.filter(company_id=cid).count()
    with as_user(ceo):
        t = tr.instant_transfer(company_id=cid, actor_id=ceo.pk, from_account_id=w["onhand"].pk,
                                to_account_id=w["home"].pk, amount=D("321.07"), purpose="", idempotency_key="i-1")
        again = tr.instant_transfer(company_id=cid, actor_id=ceo.pk, from_account_id=w["onhand"].pk,
                                    to_account_id=w["home"].pk, amount=D("321.07"), purpose="",
                                    idempotency_key="i-1")
        with pytest.raises(lex.LedgerError):  # офисная касса — только через 1040 с подтверждением кассира
            tr.instant_transfer(company_id=cid, actor_id=ceo.pk, from_account_id=w["onhand"].pk,
                                to_account_id=w["office"].pk, amount=D("1.00"), purpose="", idempotency_key="i-2")
    assert t.pk == again.pk and t.status == "RECEIVED" and t.is_confidential
    assert JournalEntry.unscoped.filter(company_id=cid).count() == before + 1
    assert transit(cid) is None or bal(transit(cid)) == ZERO
    entry = JournalEntry.unscoped.get(source_id=t.pk)
    assert entry.is_confidential and not EntryLine.unscoped.filter(entry=entry, is_confidential=False).exists()
    assert not EntryLine.unscoped.filter(entry=entry, account_code="1040").exists()
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        u = users[role]
        with as_user(u), pytest.raises(tex.NotFound):
            tr.instant_transfer(company_id=cid, actor_id=u.pk, from_account_id=w["onhand"].pk,
                                to_account_id=w["home"].pk, amount=D("1.00"), purpose="", idempotency_key=tkey())
    assert_books_consistent(cid)


@pytest.mark.django_db
def test_ceo_to_office_goes_through_transit_and_send_entry_is_confidential(company, users, w):
    ceo, cashier, cid = users["CEO"], users["CASHIER"], company.pk
    t = new_transfer(ceo, w["onhand"], w["office"], "700.00")
    assert bal(transit(cid)) == D("700.00") and bal(w["office"]) == D("10000.00")
    send_entry = JournalEntry.unscoped.get(pk=t.send_entry_id)
    assert send_entry.is_confidential, "проводка, затрагивающая 1005, должна быть конфиденциальна целиком"
    assert EntryLine.unscoped.filter(entry=send_entry, is_confidential=True).count() == 2
    t = confirm(cashier, t)
    assert bal(w["office"]) == D("10700.00") and bal(transit(cid)) == ZERO
    assert not JournalEntry.unscoped.get(pk=t.receive_entry_id).is_confidential
    assert_books_consistent(cid)


# ---------------------------------------------------------------- оплата и поступление

@pytest.mark.django_db
def test_payment_without_document_is_advance_not_expense(company, users, w):
    """Решения №2/№37: оплата без проверенного документа — Дт 1210, расход не признаётся."""
    cashier, cid = users["CASHIER"], company.pk
    e = pay(cashier, w["office"], "2500.00")
    assert sorted(EntryLine.unscoped.filter(entry=e).values_list("account_code", "side", "amount")) == [
        ("1020", "CREDIT", D("2500.00")), ("1210", "DEBIT", D("2500.00"))]
    assert not EntryLine.unscoped.filter(company_id=cid, account_code__regex=r"^[456]").exists()
    assert bal(w["office"]) == D("7500.00")
    with pytest.raises(lex.InsufficientFunds) as err:
        pay(cashier, w["office"], "7500.01")
    assert not any(ch.isdigit() for ch in str(err.value)), "текст ошибки не должен раскрывать остаток"
    assert bal(w["office"]) == D("7500.00")
    pay(cashier, w["office"], "7500.00")
    assert bal(w["office"]) == ZERO
    assert_books_consistent(cid)


@pytest.mark.django_db
def test_user_cannot_operate_foreign_or_confidential_account(company, users, w):
    cid = company.pk
    for role, acc, op in [("CASHIER", "bank", "PAY_BANK"), ("CASHIER", "home", "PAY_HOME"),
                          ("CASHIER", "onhand", "PAY_CEO"), ("ACCOUNTANT", "office", "PAY_CASHIER"),
                          ("ACCOUNTANT", "home", "PAY_HOME"), ("REQUESTER", "office", "PAY_CASHIER"),
                          ("CHIEF_ENGINEER", "onhand", "PAY_CEO")]:
        with pytest.raises(tex.NotFound) as err:
            pay(users[role], w[acc], "1.00", op)
        assert str(err.value) == "Счёт не найден"
    with as_user(users["CASHIER"]), pytest.raises(lex.LedgerError):  # транзитный счёт — только система
        tr.pay_from_account(company_id=cid, actor_id=users["CASHIER"].pk,
                            money_account_id=tr.get_transit_account(cid, "TJS").pk, amount=D("1.00"),
                            counterparty_id=uuid.uuid4(), payment_request_id=None, operation_type="PAY_CASHIER",
                            entry_date=business_today(), idempotency_key=tkey())
    assert money_total(cid) == D("10000.00") + D("20000.00") + D("777123.45") + D("50321.07")


@pytest.mark.django_db
def test_customer_cash_goes_to_1005_as_advance_not_income(company, users, w):
    """ТЗ §7, §19; решение №5: наличные заказчика — Дт 1005 / Кт 2020; аванс не доход."""
    ceo, cid = users["CEO"], company.pk
    with as_user(ceo):
        e = tr.receive_to_account(
            company_id=cid, actor_id=ceo.pk, money_account_id=w["onhand"].pk, amount=D("60000.00"),
            credit_line=Line("2020", "CREDIT", D("60000.00"), counterparty_id=uuid.uuid4(), project_id=uuid.uuid4()),
            operation_type="CUST_ADVANCE", entry_date=business_today(), idempotency_key=tkey())
    assert JournalEntry.unscoped.get(pk=e.pk).is_confidential
    assert not EntryLine.unscoped.filter(company_id=cid, account_code__startswith="4").exists()
    assert bal(w["onhand"]) == D("110321.07")
    assert_books_consistent(cid)


@pytest.mark.django_db
def test_opening_balance_cannot_be_entered_twice(company, users, w):
    """Нет двойного учёта начальных остатков: повторный ввод по счёту — только после сторно прежнего."""
    ceo, cid = users["CEO"], company.pk
    with as_user(ceo):
        with pytest.raises(lex.OpeningSourceConflict):
            tr.set_opening_balance(company_id=cid, actor_id=ceo.pk, money_account_id=w["office"].pk,
                                   amount=D("1.00"), entry_date=business_today(), idempotency_key=tkey())
        first = JournalEntry.unscoped.get(company_id=cid, operation_type="OPENING_PROVISIONAL",
                                          source_id=w["office"].pk)
        reverse_entry(company_id=cid, actor_id=ceo.pk, entry_id=first.pk, adjustment_id=None,
                      idempotency_key=tkey(), reason="QA: замена временного остатка")
        assert bal(w["office"]) == ZERO
        tr.set_opening_balance(company_id=cid, actor_id=ceo.pk, money_account_id=w["office"].pk,
                               amount=D("9999.99"), entry_date=business_today(), idempotency_key=tkey())
    assert bal(w["office"]) == D("9999.99")
    # 3090 = все введённые остатки в TJS-эквиваленте (валюта: 4000 USD по 10.50), сторно и повтор учтены один раз
    assert ledger_sum(cid, "amount_base", account_code="3090") == -(money_total(cid) + D("4000.00") * D("10.5"))
    for role in ("CASHIER", "ACCOUNTANT"):
        u = users[role]
        with as_user(u), pytest.raises(lex.LedgerError):
            tr.set_opening_balance(company_id=cid, actor_id=u.pk, money_account_id=w["adv"].pk, amount=D("1.00"),
                                   entry_date=business_today(), idempotency_key=tkey())
    assert_books_consistent(cid)


# ---------------------------------------------------------------- резервы (решение №6)

@pytest.mark.django_db
def test_reservation_is_not_money_and_free_is_balance_minus_reserves(company, users, w):
    ceo, cashier, cid = users["CEO"], users["CASHIER"], company.pk
    fund = D("10000.00") + D("20000.00") + D("777123.45") + D("50321.07")
    entries = JournalEntry.unscoped.filter(company_id=cid).count()
    balances = {k: bal(w[k]) for k in ("onhand", "home", "office", "bank")}
    r1, r2 = uuid.uuid4(), uuid.uuid4()
    with as_user(ceo):
        tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, currency="TJS",
                              amount=D("80000.00"), funding_mode="FUNDED")
        # повтор той же команды не удваивает резерв
        tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, currency="TJS",
                              amount=D("80000.00"), funding_mode="FUNDED")
        snap = tr.free_funds(company_id=cid, currency="TJS")
        assert (snap.total, snap.reserved_funded, snap.free, snap.unfunded) == (
            fund, D("80000.00"), fund - D("80000.00"), ZERO)
        with pytest.raises(tex.InsufficientFreeFunds) as err:
            tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r2, currency="TJS",
                                  amount=snap.free + D("0.01"), funding_mode="FUNDED")
        assert not any(ch.isdigit() for ch in str(err.value))
        # будущее финансирование: обязательство есть, но деньгами не обеспечено и свободные средства не уменьшает
        tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r2, currency="TJS",
                              amount=D("5000000.00"), funding_mode="FUTURE_FUNDING")
        snap = tr.free_funds(company_id=cid, currency="TJS")
        assert (snap.free, snap.unfunded) == (fund - D("80000.00"), D("5000000.00"))
        assert tr.has_sufficient_funds(company_id=cid, currency="TJS", amount=snap.free)
        assert not tr.has_sufficient_funds(company_id=cid, currency="TJS", amount=snap.free + D("0.01"))
    # резерв не изменил ни одного остатка и не создал ни одной проводки
    assert {k: bal(w[k]) for k in balances} == balances
    assert JournalEntry.unscoped.filter(company_id=cid).count() == entries

    # оплата уменьшает и деньги, и резерв: сумма не учитывается дважды
    e = pay(cashier, w["office"], "3000.00")
    with as_user(ceo):
        tr.consume_reservation(company_id=cid, actor_id=cashier.pk, payment_request_id=r1, amount=D("3000.00"),
                               reason="оплата", entry_id=e.pk)
        snap = tr.free_funds(company_id=cid, currency="TJS")
        assert (snap.total, snap.reserved_funded, snap.free) == (
            fund - D("3000.00"), D("77000.00"), fund - D("80000.00"))
        # возврат восстанавливает резерв не выше утверждённой суммы
        tr.restore_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, amount=D("999999.00"),
                               reason="возврат")
        assert Reservation.unscoped.get(payment_request_id=r1).amount == D("80000.00")
        # оплата сверх остатка резерва — резерв до нуля, не в минус
        tr.consume_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, amount=D("80000.01"),
                               reason="сверх лимита")
        assert Reservation.unscoped.get(payment_request_id=r1).amount == ZERO
        tr.restore_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, amount=D("500.00"),
                               reason="возврат")
        released = tr.release_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, reason="отмена")
        assert (released.status, released.amount) == ("RELEASED", ZERO)
        assert tr.free_funds(company_id=cid, currency="TJS").reserved_funded == ZERO
        assert tr.release_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=r1, reason="x") is None
    r = Reservation.unscoped.get(payment_request_id=r1)
    assert sum(r.events.values_list("delta", flat=True)) == r.amount == ZERO  # история резерва сходится с остатком


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_fund_figures_only_for_ceo(company, users, w, role):
    """Фонд валюты включает 1005 и домашнюю кассу — не-CEO не получает ни суммы, ни признака достаточности."""
    u, cid = users[role], company.pk
    with as_user(u):
        for call in (
            lambda: tr.free_funds(company_id=cid, currency="TJS"),
            lambda: tr.has_sufficient_funds(company_id=cid, currency="TJS", amount=D("1.00")),
            lambda: tr.create_reservation(company_id=cid, actor_id=u.pk, payment_request_id=uuid.uuid4(),
                                          currency="TJS", amount=D("1.00"), funding_mode="FUNDED"),
        ):
            with pytest.raises(lex.LedgerError) as err:
                call()
            assert not any(ch.isdigit() for ch in str(err.value))
    assert not Reservation.unscoped.filter(company_id=cid).exists()


# ---------------------------------------------------------------- обмен валют

@pytest.mark.django_db
def test_fx_buy_then_sell_realized_difference_and_zero_residue(company, users, w):
    cashier, cid = users["CASHIER"], company.pk
    office, usd = w["office"], w["office_usd"]  # 1000 USD по 10.50 = 10 500.00 TJS

    def fx(src, dst, a_from, a_to, **kw):
        with as_user(cashier):
            return tr.exchange_currency(company_id=cid, actor_id=cashier.pk, from_account_id=src.pk,
                                        to_account_id=dst.pk, amount_from=D(a_from), amount_to=D(a_to),
                                        idempotency_key=kw.pop("key", None) or tkey(), **kw)

    x = fx(office, usd, "2200.00", "200.00")  # покупка 200 USD по 11.00: результата нет
    assert x.realized_difference == ZERO
    assert (bal(usd), bal(usd, base=True), bal(office)) == (D("1200.00"), D("12700.00"), D("7800.00"))
    assert not EntryLine.unscoped.filter(company_id=cid, account_code__in=["4030", "6050"]).exists()

    x = fx(usd, office, "300.00", "3300.00", key="fx-1")  # средняя 10.5833…: себестоимость 3175.00, доход 125.00
    assert (x.carrying_base, x.realized_difference) == (D("3175.00"), D("125.00"))
    assert fx(usd, office, "300.00", "3300.00", key="fx-1").pk == x.pk  # повтор не проводит второй раз
    with pytest.raises(lex.IdempotencyConflict):
        fx(usd, office, "300.00", "3300.01", key="fx-1")
    assert ledger_sum(cid, account_code="4030") == D("-125.00")
    assert (bal(usd), bal(usd, base=True), bal(office)) == (D("900.00"), D("9525.00"), D("11100.00"))

    x = fx(usd, office, "400.00", "4000.00", fee="12.50", fee_currency="TJS")  # убыток 233.33 + комиссия
    assert x.realized_difference == D("4000.00") - D("4233.33")
    assert ledger_sum(cid, account_code="6050") == D("233.33") and ledger_sum(cid, account_code="6040") == D("12.50")
    with pytest.raises(lex.InsufficientFunds):
        fx(usd, office, "500.01", "5000.00")
    fx(usd, office, "500.00", "5400.00")  # остаток валюты продан полностью
    assert (bal(usd), bal(usd, base=True)) == (ZERO, ZERO), "после полной продажи не должно оставаться копеек"
    # курсовые разницы и комиссия объясняют всё изменение TJS-эквивалента
    assert_books_consistent(cid)
    with as_user(users["CEO"]):
        tb = ledger_selectors.trial_balance(cid)
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)


@pytest.mark.django_db
def test_fx_only_between_own_accounts(company, users, w):
    cid, accountant, cashier = company.pk, users["ACCOUNTANT"], users["CASHIER"]
    for actor, a, b in [(accountant, "office", "office_usd"), (cashier, "office", "home_usd"),
                        (cashier, "home", "office_usd")]:
        with as_user(actor), pytest.raises(tex.NotFound):
            tr.exchange_currency(company_id=cid, actor_id=actor.pk, from_account_id=w[a].pk,
                                 to_account_id=w[b].pk, amount_from=D("10.00"), amount_to=D("1.00"),
                                 idempotency_key=tkey())
    with as_user(cashier), pytest.raises(lex.LedgerError):  # одна валюта — это не обмен
        tr.exchange_currency(company_id=cid, actor_id=cashier.pk, from_account_id=w["office"].pk,
                             to_account_id=w["office"].pk, amount_from=D("10.00"), amount_to=D("1.00"),
                             idempotency_key=tkey())


# ---------------------------------------------------------------- ежедневная сверка (ТЗ §16)

@pytest.mark.django_db
def test_reconciliation_discrepancy_never_changes_balance(company, users, w):
    cashier, cid, today = users["CASHIER"], company.pk, business_today()
    pay(cashier, w["office"], "250.00")
    entries = JournalEntry.unscoped.filter(company_id=cid).count()
    with as_user(cashier):
        with pytest.raises(lex.LedgerError):  # будущий день
            tr.reconcile_cash(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk,
                              day=today.replace(year=today.year + 1), actual=D("1.00"), idempotency_key=tkey())
        rec = tr.reconcile_cash(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk, day=today,
                                actual=D("9700.00"), idempotency_key="rec-1", explanation="не хватает 50")
        assert (rec.status, rec.calculated, rec.difference, rec.paid) == (
            "DISCREPANCY", D("9750.00"), D("-50.00"), D("250.00"))
        assert tr.reconcile_cash(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk, day=today,
                                 actual=D("9700.00"), idempotency_key="rec-1").pk == rec.pk
        with pytest.raises(tex.AlreadyReconciled):  # «переиграть» сверку нельзя
            tr.reconcile_cash(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk, day=today,
                              actual=D("9750.00"), idempotency_key=tkey())
    assert bal(w["office"]) == D("9750.00"), "остаток не исправляется автоматически"
    assert JournalEntry.unscoped.filter(company_id=cid).count() == entries
    pay(cashier, w["office"], "1.00")  # расхождение день не закрывает
    from apps.audit.models import AuditEvent

    assert AuditEvent.objects.filter(company_id=cid, action="treasury.cash_discrepancy").exists()


@pytest.mark.django_db
def test_matched_reconciliation_closes_day_for_that_account_only(company, users, w):
    cashier, accountant, cid, today = users["CASHIER"], users["ACCOUNTANT"], company.pk, business_today()
    with as_user(cashier):
        rec = tr.reconcile_cash(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk, day=today,
                                actual=D("10000.00"), idempotency_key=tkey())
    assert rec.status == "MATCHED"
    with pytest.raises(lex.PeriodClosed):
        pay(cashier, w["office"], "1.00")
    pay(accountant, w["bank"], "1.00", "PAY_BANK")  # другой счёт не закрыт
    assert bal(w["office"]) == D("10000.00")


@pytest.mark.django_db
def test_reconciliation_rights(company, users, w):
    """Кассир сверяет только свою кассу; домашнюю кассу и 1005 — только CEO; бухгалтер не сверяет."""
    cid, today = company.pk, business_today()
    for role, acc in [("CASHIER", "home"), ("CASHIER", "onhand"), ("CASHIER", "bank"), ("ACCOUNTANT", "bank"),
                      ("ACCOUNTANT", "office"), ("REQUESTER", "office"), ("CHIEF_ENGINEER", "home")]:
        u = users[role]
        with as_user(u), pytest.raises(tex.NotFound):
            tr.reconcile_cash(company_id=cid, actor_id=u.pk, money_account_id=w[acc].pk, day=today,
                              actual=D("0.00"), idempotency_key=tkey())
        with as_user(u), pytest.raises(tex.NotFound):
            if role == "ACCOUNTANT" and acc == "bank":
                raise tex.NotFound("предпросмотр своего банка допустим")  # бухгалтер ответственный за счёт
            tr.reconciliation_preview(company_id=cid, actor_id=u.pk, money_account_id=w[acc].pk, day=today)
    ceo = users["CEO"]
    with as_user(ceo):
        for acc, amount in (("home", "777123.45"), ("onhand", "50321.07")):
            rec = tr.reconcile_cash(company_id=cid, actor_id=ceo.pk, money_account_id=w[acc].pk, day=today,
                                    actual=D(amount), idempotency_key=tkey())
            assert rec.status == "MATCHED" and rec.is_confidential


# ---------------------------------------------------------------- конкурентность (настоящие параллельные транзакции)

def run_parallel(jobs):
    """jobs: [(user, callable)] — каждый в своём потоке, своём соединении и своей транзакции."""
    barrier, out = threading.Barrier(len(jobs)), [None] * len(jobs)

    def worker(i, user, fn):
        try:
            barrier.wait(30)
            with company_context(user.company_id, user_id=user.pk, role=user.role), transaction.atomic():
                out[i] = ("ok", fn())
        except Exception as exc:  # noqa: BLE001 — исход фиксируется и проверяется тестом
            out[i] = (type(exc).__name__, str(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(i, u, f)) for i, (u, f) in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join(90) for t in threads]
    assert all(o is not None for o in out), "поток не завершился (взаимная блокировка?)"
    return out


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_payments_cannot_double_spend(company, users):
    """T-34: в кассе 1000; 8 одновременных оплат по 300 — проходят ровно три, остаток 100."""
    w = build_treasury_world(company, users, with_transfers=False)
    cashier, cid = users["CASHIER"], company.pk
    pay(cashier, w["office"], "9000.00")
    assert bal(w["office"]) == D("1000.00")

    def job():
        return tr.pay_from_account(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk,
                                   amount=D("300.00"), counterparty_id=uuid.uuid4(), payment_request_id=None,
                                   operation_type="PAY_CASHIER", entry_date=business_today(),
                                   idempotency_key=tkey()).pk

    out = run_parallel([(cashier, job)] * 8)
    kinds = [k for k, _ in out]
    assert set(kinds) <= {"ok", "InsufficientFunds", "LedgerError"}, out
    assert kinds.count("ok") == 3, out
    assert bal(w["office"]) == D("100.00")
    assert_books_consistent(cid)


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_same_payment_key_pays_once(company, users):
    """Повтор одной и той же оплаты (двойной щелчок, повтор запроса) списывает деньги один раз."""
    w = build_treasury_world(company, users, with_transfers=False)
    cashier, cid, key, cp = users["CASHIER"], company.pk, tkey(), uuid.uuid4()

    def job():
        return tr.pay_from_account(company_id=cid, actor_id=cashier.pk, money_account_id=w["office"].pk,
                                   amount=D("400.00"), counterparty_id=cp, payment_request_id=None,
                                   operation_type="PAY_CASHIER", entry_date=business_today(), idempotency_key=key).pk

    out = run_parallel([(cashier, job)] * 6)
    assert {k for k, _ in out} <= {"ok", "IdempotencyConflict"}, out
    assert len({v for k, v in out if k == "ok"}) == 1
    assert bal(w["office"]) == D("9600.00")
    assert JournalEntry.unscoped.filter(company_id=cid, operation_type="PAY_CASHIER").count() == 1
    assert_books_consistent(cid)


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_reservations_cannot_overbook_fund(company, users):
    """Фонд USD = 4000 (1000 офис + 3000 дом). Шесть одновременных резервов по 1500 — проходят ровно два."""
    build_treasury_world(company, users, with_transfers=False)
    ceo, cid = users["CEO"], company.pk

    def job():
        return tr.create_reservation(company_id=cid, actor_id=ceo.pk, payment_request_id=uuid.uuid4(),
                                     currency="USD", amount=D("1500.00"), funding_mode="FUNDED").pk

    out = run_parallel([(ceo, job)] * 6)
    kinds = [k for k, _ in out]
    assert set(kinds) <= {"ok", "InsufficientFreeFunds"}, out
    assert kinds.count("ok") == 2, out
    with as_user(ceo):
        snap = tr.free_funds(company_id=cid, currency="USD")
    assert (snap.total, snap.reserved_funded, snap.free) == (D("4000.00"), D("3000.00"), D("1000.00"))


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_send_and_confirm_post_once(company, users):
    w = build_treasury_world(company, users, with_transfers=False)
    cashier, accountant, cid = users["CASHIER"], users["ACCOUNTANT"], company.pk
    t = new_transfer(cashier, w["office"], w["bank"], "1000.00", send=False)

    def send():
        return tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=tkey()).status

    out = run_parallel([(cashier, send)] * 5)
    assert [k for k, _ in out].count("ok") == 1, out
    assert {k for k, _ in out} <= {"ok", "InvalidState", "IdempotencyConflict", "LedgerError"}, out
    assert (bal(w["office"]), bal(transit(cid))) == (D("9000.00"), D("1000.00"))

    def conf():
        return tr.confirm_transfer(company_id=cid, actor_id=accountant.pk, transfer_id=t.pk,
                                   received_amount=D("1000.00"), idempotency_key=tkey()).status

    out = run_parallel([(accountant, conf)] * 5)
    assert [k for k, _ in out].count("ok") == 1, out
    assert (bal(w["bank"]), bal(transit(cid))) == (D("21000.00"), ZERO)
    assert JournalEntry.unscoped.filter(company_id=cid, source_id=t.pk).count() == 2
    assert_books_consistent(cid)


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_opposite_transfers_and_payments_do_not_deadlock(company, users):
    """Встречные операции над одной парой счетов: единый порядок блокировок, без взаимных блокировок и потерь."""
    w = build_treasury_world(company, users, with_transfers=False)
    cashier, accountant, cid = users["CASHIER"], users["ACCOUNTANT"], company.pk
    total = money_total(cid)
    ab = [new_transfer(cashier, w["office"], w["bank"], "10.00", send=False) for _ in range(4)]
    ba = [new_transfer(accountant, w["bank"], w["office"], "7.00", send=False) for _ in range(4)]

    def send(user, t):
        return lambda: tr.send_transfer(company_id=cid, actor_id=user.pk, transfer_id=t.pk,
                                        idempotency_key=tkey()).status

    def payment(user, acc, op):
        return lambda: tr.pay_from_account(company_id=cid, actor_id=user.pk, money_account_id=acc.pk,
                                           amount=D("1.00"), counterparty_id=uuid.uuid4(), payment_request_id=None,
                                           operation_type=op, entry_date=business_today(), idempotency_key=tkey()).pk

    jobs = [(cashier, send(cashier, t)) for t in ab] + [(accountant, send(accountant, t)) for t in ba]
    jobs += [(cashier, payment(cashier, w["office"], "PAY_CASHIER")),
             (accountant, payment(accountant, w["bank"], "PAY_BANK"))]
    out = run_parallel(jobs)
    assert all(k == "ok" for k, _ in out), out
    jobs = [(accountant, lambda t=t: tr.confirm_transfer(company_id=cid, actor_id=accountant.pk, transfer_id=t.pk,
                                                         received_amount=t.amount, idempotency_key=tkey()).status)
            for t in ab]
    jobs += [(cashier, lambda t=t: tr.confirm_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk,
                                                       received_amount=t.amount, idempotency_key=tkey()).status)
             for t in ba]
    out = run_parallel(jobs)
    assert all(k == "ok" for k, _ in out), out
    assert (bal(w["office"]), bal(w["bank"])) == (D("10000.00") - 40 + 28 - 1, D("20000.00") + 40 - 28 - 1)
    assert bal(transit(cid)) == ZERO and money_total(cid) == total - 2
    assert_books_consistent(cid)

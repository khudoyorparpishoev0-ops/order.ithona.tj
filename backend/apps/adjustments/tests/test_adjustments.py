"""Корректировки (ТЗ §26, сценарий T-19, T-40): запрос → утверждение директором → сторно/корректирующая проводка.
Все суммы и названия вымышленные."""
import uuid

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.adjustments import selectors, services
from apps.adjustments.exceptions import AdjustmentError, InvalidState, NotAdjustable, NotFound
from apps.adjustments.models import AdjustmentRequest
from apps.audit.models import AuditEvent
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import AdjustmentNotApproved, InsufficientFunds, UnbalancedEntry
from apps.ledger.models import JournalEntry
from apps.ledger.services import post_entry
from apps.ledger.tests.helpers import D, post, simple_lines, uid
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import as_user, bal, fund, key

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)


def request(user, target_type, target_id, reason="Ошибка в сумме", corrected=None, k=None):
    with as_user(user):
        return services.request_adjustment(company_id=user.company_id, actor_id=user.pk, target_type=target_type,
                                           target_id=target_id, reason=reason, corrected_data=corrected,
                                           idempotency_key=k or key())


def approve(user, adj, **kw):
    with as_user(user):
        return services.approve_adjustment(company_id=user.company_id, actor_id=user.pk, adjustment_id=adj.pk, **kw)


def reject(user, adj, reason="Не подтверждено"):
    with as_user(user):
        return services.reject_adjustment(company_id=user.company_id, actor_id=user.pk, adjustment_id=adj.pk,
                                          reason=reason)


def expense(company, actor, amount="100.00", cat=None, cp=None):
    return post(company, actor, simple_lines(amount, counterparty=cp, category=cat), entry_date=TODAY)


def bal6010(company, cat):
    return ledger_selectors.account_balance(company.pk, "6010", expense_category_id=cat).amount_base


def test_t19_reversal_by_approved_adjustment(company, ceo, users):
    accountant, cat = users["ACCOUNTANT"], uid()
    entry = expense(company, accountant, cat=cat)
    adj = request(accountant, "journal_entry", entry.pk)
    assert (adj.status, adj.kind, adj.number > 0) == ("REQUESTED", "REVERSAL", True)
    assert adj.original_data["lines"][0]["amount"] == "100.00"  # «было» заполнил сервер, суммы — строками
    with as_user(ceo):
        assert bal6010(company, cat) == D("100.00")  # запрос сам по себе ничего не меняет
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):  # утверждает только директор
        with pytest.raises(NotFound):
            approve(users[role], adj)
    adj = approve(ceo, adj, comment="Согласен")
    assert (adj.status, adj.self_approved, adj.decided_by_id) == ("POSTED", False, ceo.pk)
    entry.refresh_from_db()
    reversal = JournalEntry.unscoped.get(pk=adj.reversal_entry_id)
    assert (entry.status, entry.reversed_by_id) == ("REVERSED", reversal.pk)
    assert (reversal.operation_type, reversal.adjustment_id, reversal.description) == ("REVERSAL", adj.pk, adj.reason)
    with as_user(ceo):
        assert bal6010(company, cat) == D("0.00")
    assert approve(ceo, adj).pk == adj.pk  # повтор — без второй проводки
    assert JournalEntry.unscoped.filter(company=company, adjustment_id=adj.pk).count() == 1
    actions = set(AuditEvent.objects.filter(object_id=str(adj.pk)).values_list("action", flat=True))
    assert {"adjustments.requested", "adjustments.approved_and_posted"} <= actions


def test_correction_replaces_wrong_amount(company, ceo, users):
    accountant, cat, cp = users["ACCOUNTANT"], uid(), uid()
    entry = expense(company, accountant, "100.00", cat, cp)
    good = [{"account": "6010", "side": "DEBIT", "amount": "80.00", "expense_category_id": str(cat)},
            {"account": "2010", "side": "CREDIT", "amount": "80.00", "counterparty_id": str(cp)}]
    with pytest.raises(UnbalancedEntry):
        request(accountant, "journal_entry", entry.pk, corrected={"lines": [good[0], {**good[1], "amount": "79.00"}]})
    with pytest.raises(AdjustmentError):  # float запрещён
        request(accountant, "journal_entry", entry.pk, corrected={"lines": [{**good[0], "amount": 80.0}, good[1]]})
    with pytest.raises(AdjustmentError):
        request(accountant, "journal_entry", entry.pk, corrected={"entry_date": "2026-01-01"})
    adj = request(accountant, "journal_entry", entry.pk, corrected={"lines": good})
    assert adj.kind == "CORRECTION"
    assert [p["operation_type"] for p in services.preview(adj)] == ["REVERSAL", "CORRECTION"]
    adj = approve(ceo, adj)
    correction = JournalEntry.unscoped.get(pk=adj.result_entry_id)
    assert (correction.operation_type, correction.adjustment_id, correction.approved_by_id) == (
        "CORRECTION", adj.pk, ceo.pk)
    with as_user(ceo):
        assert bal6010(company, cat) == D("80.00")
        assert ledger_selectors.account_balance(company.pk, "2010", counterparty_id=cp).amount_base == D("80.00")


def test_request_rules(company, ceo, users):
    accountant, cashier = users["ACCOUNTANT"], users["CASHIER"]
    entry = expense(company, accountant)
    for bad in ("", "   "):
        with pytest.raises(AdjustmentError):
            request(accountant, "journal_entry", entry.pk, reason=bad)
    with pytest.raises(NotFound):  # чужая операция для не-директора не существует
        request(cashier, "journal_entry", entry.pk)
    with pytest.raises(NotFound):
        request(accountant, "journal_entry", uuid.uuid4())
    for role in ("CHIEF_ENGINEER", "REQUESTER"):
        with pytest.raises(NotFound):
            request(users[role], "journal_entry", entry.pk)
    k = key()
    adj = request(accountant, "journal_entry", entry.pk, k=k)
    assert request(accountant, "journal_entry", entry.pk, k=k).pk == adj.pk  # идемпотентность
    with pytest.raises(InvalidState), transaction.atomic():  # одна открытая корректировка на объект
        request(ceo, "journal_entry", entry.pk)
    with pytest.raises(AdjustmentError):
        reject(ceo, adj, reason=" ")
    with pytest.raises(NotFound):
        reject(accountant, adj)
    adj = reject(ceo, adj)
    assert (adj.status, adj.decision_comment) == ("REJECTED", "Не подтверждено")
    with pytest.raises(InvalidState):
        approve(ceo, adj)
    entry.refresh_from_db()
    assert entry.status == "POSTED"
    again = request(ceo, "journal_entry", entry.pk)  # после отклонения можно запросить заново
    again = approve(ceo, again)
    assert again.self_approved is True  # директор утвердил собственный запрос — зафиксировано
    with pytest.raises(NotAdjustable):  # уже сторнировано
        request(ceo, "journal_entry", entry.pk)
    with pytest.raises(NotAdjustable):  # сторнирующая проводка не корректируется
        request(ceo, "journal_entry", again.reversal_entry_id)


def test_entry_may_reference_only_approved_adjustment(company, ceo, users):
    entry = expense(company, ceo)
    adj = request(ceo, "journal_entry", entry.pk)
    for adjustment_id in (uuid.uuid4(), adj.pk):  # несуществующая и только запрошенная
        with as_user(ceo), pytest.raises(AdjustmentNotApproved):
            post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="CORRECTION", entry_date=TODAY,
                       lines=simple_lines(), idempotency_key=key(), adjustment_id=adjustment_id)
    adj = approve(ceo, adj)
    with as_user(ceo), pytest.raises(AdjustmentNotApproved):  # проведённая корректировка повторно не используется
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="CORRECTION", entry_date=TODAY,
                   lines=simple_lines(), idempotency_key=key(), adjustment_id=adj.pk)


def test_failed_posting_rolls_back_approval(company, ceo, users, acc):
    cat = uid()
    entry = expense(company, ceo, cat=cat)
    lines = [{"account": "6010", "side": "DEBIT", "amount": "100.00", "expense_category_id": str(cat)},
             {"account": "1020", "side": "CREDIT", "amount": "100.00", "money_account_id": str(acc.office.pk)}]
    adj = request(ceo, "journal_entry", entry.pk, corrected={"lines": lines})
    with pytest.raises(InsufficientFunds):  # в кассе нет денег — корректирующая проводка невозможна
        approve(ceo, adj)
    adj.refresh_from_db()
    entry.refresh_from_db()
    assert (adj.status, adj.decided_by_id, entry.status) == ("REQUESTED", None, "POSTED")
    assert not JournalEntry.unscoped.filter(company=company, adjustment_id=adj.pk).exists()
    fund(ceo, acc.office, "300.00")
    adj = approve(ceo, adj)
    assert adj.status == "POSTED" and bal(acc.office) == D("200.00")


def reconcile(user, account, actual):
    with as_user(user):
        return treasury.reconcile_cash(company_id=user.company_id, actor_id=user.pk, money_account_id=account.pk,
                                       day=TODAY, actual=D(actual), idempotency_key=key(), explanation="пересчёт")


def test_cash_shortage_only_by_approved_adjustment(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.office, "1000.00")
    rec = reconcile(cashier, acc.office, "950.00")
    assert rec.status == "DISCREPANCY" and bal(acc.office) == D("1000.00")  # остаток сам не исправляется
    with as_user(ceo), pytest.raises(AdjustmentNotApproved):
        treasury.post_cash_correction(company_id=company.pk, actor_id=ceo.pk, reconciliation_id=rec.pk,
                                      adjustment_id=uuid.uuid4(), reason="без корректировки")
    with pytest.raises(treasury.NotFound):  # бухгалтер к кассе отношения не имеет
        request(users["ACCOUNTANT"], "cash_reconciliation", rec.pk)
    adj = request(cashier, "cash_reconciliation", rec.pk, reason="Недостача при пересчёте")
    assert (adj.kind, adj.corrected_data["amount"]) == ("CASH_SHORTAGE", "50.00")
    with as_user(cashier), pytest.raises(treasury.Forbidden):
        treasury.post_cash_correction(company_id=company.pk, actor_id=cashier.pk, reconciliation_id=rec.pk,
                                      adjustment_id=adj.pk, reason="сам")
    assert bal(acc.office) == D("1000.00")
    adj = approve(ceo, adj)
    entry = JournalEntry.unscoped.get(pk=adj.result_entry_id)
    assert (entry.operation_type, entry.adjustment_id) == ("CASH_SHORTAGE", adj.pk)
    assert bal(acc.office) == D("950.00")
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "6090").amount_base == D("50.00")
        assert selectors.is_resolved(company.pk, "cash_reconciliation", rec.pk)
    with pytest.raises(NotAdjustable):  # расхождение уже урегулировано — второй раз нельзя
        request(cashier, "cash_reconciliation", rec.pk)


def test_cash_surplus_and_confidential_home_cash(company, ceo, users, acc):
    fund(ceo, acc.home, "500.00")
    rec = reconcile(ceo, acc.home, "520.00")
    adj = request(ceo, "cash_reconciliation", rec.pk, reason="Излишек")
    assert (adj.kind, adj.is_confidential) == ("CASH_SURPLUS", True)
    for role in ("ACCOUNTANT", "CASHIER"):  # корректировка по домашней кассе для остальных не существует
        with as_user(users[role]):
            assert not selectors.visible_adjustments(company.pk, users[role].pk).exists()
            with pytest.raises(NotFound):
                selectors.get_adjustment(company.pk, users[role].pk, adj.pk)
    adj = approve(ceo, adj)
    assert bal(acc.home) == D("520.00")
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "6090").amount_base == D("-20.00")
    assert JournalEntry.unscoped.get(pk=adj.result_entry_id).is_confidential is True


def test_transfer_discrepancy_resolved_through_adjustment(company, ceo, users, acc):
    cashier = users["CASHIER"]
    fund(ceo, acc.home, "2000.00")
    with as_user(ceo):
        t = treasury.create_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home.pk,
                                     to_account_id=acc.office.pk, amount=D("500.00"), purpose="В офис",
                                     idempotency_key=key())
        t = treasury.send_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, idempotency_key=key())
    with pytest.raises(NotAdjustable):  # проводка передачи сторно по корректировке не исправляется
        request(ceo, "journal_entry", t.send_entry_id)
    with pytest.raises(NotAdjustable):  # расхождения ещё нет
        request(cashier, "transfer", t.pk, corrected={"resolution": "LOSS"})
    with as_user(cashier):
        treasury.confirm_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                  received_amount=D("460.00"), idempotency_key=key())
    with pytest.raises(AdjustmentError):
        request(cashier, "transfer", t.pk, corrected={"resolution": "KEEP"})
    adj = request(cashier, "transfer", t.pk, corrected={"resolution": "LOSS"})
    adj = approve(ceo, adj, resolution="RETURN")  # решение директора отличается от предложенного
    t.refresh_from_db()
    assert (adj.status, adj.corrected_data["resolution"], t.discrepancy_resolution) == ("POSTED", "RETURN", "RETURN")
    assert (bal(acc.home), bal(acc.office)) == (D("1540.00"), D("460.00"))
    assert JournalEntry.unscoped.get(pk=adj.result_entry_id).operation_type == "TRANSFER_DISC_RETURN"


def test_decided_adjustment_is_immutable_in_db(company, ceo, users):
    entry = expense(company, ceo)
    adj = approve(ceo, request(ceo, "journal_entry", entry.pk))
    for sql in ("UPDATE adjustments_adjustment_request SET reason = 'x' WHERE id = %s",
                "UPDATE adjustments_adjustment_request SET status = 'REQUESTED' WHERE id = %s",
                "DELETE FROM adjustments_adjustment_request WHERE id = %s"):
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql, [adj.pk])
    pending = request(ceo, "journal_entry", expense(company, ceo).pk)
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:  # содержание запроса
        cur.execute("UPDATE adjustments_adjustment_request SET target_id = %s WHERE id = %s", [uid(), pending.pk])
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("DELETE FROM adjustments_adjustment_request WHERE id = %s", [pending.pk])
    assert AdjustmentRequest.unscoped.filter(pk__in=[adj.pk, pending.pk]).count() == 2


def test_other_company_adjustment_does_not_exist(company, ceo, other_company, other_ceo):
    entry = expense(company, ceo)
    adj = request(ceo, "journal_entry", entry.pk)
    with pytest.raises(NotFound):
        request(other_ceo, "journal_entry", entry.pk)
    with pytest.raises(NotFound):
        approve(other_ceo, adj)
    with pytest.raises(NotFound):
        reject(other_ceo, adj)
    with as_user(other_ceo):
        assert not selectors.visible_adjustments(other_company.pk, other_ceo.pk).exists()

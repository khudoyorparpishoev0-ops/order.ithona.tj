"""Обработчик владельца объекта при сторно по корректировке (adjustments.hooks). Данные вымышленные."""
import pytest

from apps.adjustments import hooks
from apps.adjustments.exceptions import NotAdjustable
from apps.adjustments.models import AdjustmentRequest
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import JournalEntry
from apps.ledger.tests.helpers import D, post, simple_lines, uid

from .test_adjustments import approve, request

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
SOURCE = "test_owner_object"


@pytest.fixture
def calls():
    log = []
    yield log
    hooks.unregister_reversal_handler(SOURCE)


def owned_entry(company, actor, cat, amount="100.00"):
    return post(company, actor, simple_lines(amount, category=cat), entry_date=TODAY, source_type=SOURCE,
                source_id=uid())


def test_handler_runs_in_same_transaction_with_reversal(company, ceo, users, calls):
    def before(**kw):
        calls.append(("before", kw["entry"].pk, kw["adjustment"].status))

    def after(**kw):
        calls.append(("after", kw["entry"].pk, kw["reversal"].operation_type, kw["correction"],
                      kw["adjustment"].status, kw["actor_id"]))

    hooks.register_reversal_handler(SOURCE, before=before, after=after)
    cat = uid()
    entry = owned_entry(company, users["ACCOUNTANT"], cat)
    adj = approve(ceo, request(users["ACCOUNTANT"], "journal_entry", entry.pk))
    assert adj.status == "POSTED"
    assert calls == [("before", entry.pk, "REQUESTED"), ("after", entry.pk, "REVERSAL", None, "APPROVED", ceo.pk)]
    approve(ceo, adj)  # повтор по проведённой — обработчик не вызывается второй раз
    assert len(calls) == 2


def test_handler_receives_correction_entry(company, ceo, users, calls):
    hooks.register_reversal_handler(SOURCE, after=lambda **kw: calls.append(kw["correction"]))
    cat, cp = uid(), uid()
    entry = owned_entry(company, users["ACCOUNTANT"], cat)
    good = [{"account": "6010", "side": "DEBIT", "amount": "80.00", "expense_category_id": str(cat)},
            {"account": "2010", "side": "CREDIT", "amount": "80.00", "counterparty_id": str(cp)}]
    adj = approve(ceo, request(users["ACCOUNTANT"], "journal_entry", entry.pk, corrected={"lines": good}))
    assert calls[0].pk == adj.result_entry_id and calls[0].operation_type == "CORRECTION"
    assert (calls[0].source_type, calls[0].source_id) == (SOURCE, entry.source_id)  # связь с объектом сохранена


def test_handler_error_rolls_back_everything(company, ceo, users, calls):
    def after(**kw):
        raise NotAdjustable("Владелец не смог пересчитать показатели")

    hooks.register_reversal_handler(SOURCE, after=after)
    cat = uid()
    entry = owned_entry(company, users["ACCOUNTANT"], cat)
    adj = request(users["ACCOUNTANT"], "journal_entry", entry.pk)
    with pytest.raises(NotAdjustable):
        approve(ceo, adj)
    adj = AdjustmentRequest.unscoped.get(pk=adj.pk)
    entry.refresh_from_db()
    assert (adj.status, adj.decided_by_id, adj.reversal_entry_id) == ("REQUESTED", None, None)
    assert entry.status == "POSTED"
    assert not JournalEntry.unscoped.filter(company=company, adjustment_id=adj.pk).exists()
    from apps.treasury.tests.conftest import as_user
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "6010", expense_category_id=cat).amount_base == D("100.00")


def test_before_hook_can_refuse_and_nothing_is_posted(company, ceo, users, calls):
    def before(**kw):
        raise NotAdjustable("Объект закрыт")

    hooks.register_reversal_handler(SOURCE, before=before, after=lambda **kw: calls.append("after"))
    entry = owned_entry(company, users["ACCOUNTANT"], uid())
    adj = request(users["ACCOUNTANT"], "journal_entry", entry.pk)
    with pytest.raises(NotAdjustable):
        approve(ceo, adj)
    assert calls == [] and AdjustmentRequest.unscoped.get(pk=adj.pk).status == "REQUESTED"


def test_entries_of_other_sources_do_not_call_handler(company, ceo, users, calls):
    hooks.register_reversal_handler(SOURCE, after=lambda **kw: calls.append("after"))
    entry = post(company, users["ACCOUNTANT"], simple_lines(), entry_date=TODAY)
    approve(ceo, request(users["ACCOUNTANT"], "journal_entry", entry.pk))
    assert calls == []

"""Источник остатков на 01.01.2027 (канон §9.3, решение №4, сценарий T-43): активен ровно один источник;
замена временных остатков исторической цепочкой атомарна и не трогает текущие операции. Данные вымышленные."""
import datetime as dt
import uuid

import pytest

from apps.ledger import selectors
from apps.ledger.exceptions import LedgerError, OpeningSourceConflict
from apps.ledger.models import JournalEntry, OpeningSource
from apps.ledger.services import (
    Line,
    business_today,
    finalize_without_history,
    opening_source_state,
    post_opening_provisional,
    switch_opening_source,
)
from apps.ledger.tests.helpers import D, post, simple_lines, uid
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import acc, as_user, bal, fund, key  # noqa: F401

pytestmark = pytest.mark.django_db
SUPPLIER = uuid.uuid4()


def history(office, cash_total="1000.00", debt="150.00"):
    """Вымышленная история 2026: ввод остатка, прочий доход, закупка в долг. Итог: касса 1000, долг 150."""
    first = D("800.00")
    return [
        {"key": "h1", "operation_type": "OPENING_BALANCE", "entry_date": dt.date(2026, 1, 1),
         "lines": [Line("1020", "DEBIT", first, money_account_id=office.pk), Line("3090", "CREDIT", first)]},
        {"key": "h2", "operation_type": "OTHER_INCOME", "entry_date": dt.date(2026, 6, 1),
         "doc_confirmation": "CONFIRMED",
         "lines": [Line("1020", "DEBIT", D(cash_total) - first, money_account_id=office.pk),
                   Line("4020", "CREDIT", D(cash_total) - first)]},
        {"key": "h3", "operation_type": "PURCHASE_ON_CREDIT", "entry_date": dt.date(2026, 9, 1),
         "lines": [Line("6010", "DEBIT", D(debt), expense_category_id=uid()),
                   Line("2010", "CREDIT", D(debt), counterparty_id=SUPPLIER)]},
    ]


@pytest.fixture(autouse=True)
def backup_store(tmp_path, settings):
    from apps.ledger.testing import make_backup

    settings.BACKUP_DIR = str(tmp_path)
    make_backup(tmp_path, "backup-test-001")
    return tmp_path


def provisional(ceo, company, office):
    fund(ceo, office, "1000.00")
    with as_user(ceo):
        post_opening_provisional(
            company_id=company.pk, actor_id=ceo.pk, entry_date=dt.date(2026, 12, 10), idempotency_key=key(),
            scope_id=SUPPLIER, lines=[Line("3090", "DEBIT", D("150.00")),
                                      Line("2010", "CREDIT", D("150.00"), counterparty_id=SUPPLIER)])


def switch(ceo, company, entries, k=None, **kw):
    args = {"reason": "Утверждён исторический пакет", "backup_reference": "backup-test-001", **kw}
    with as_user(ceo):
        return switch_opening_source(company_id=company.pk, actor_id=ceo.pk, historical_entries=entries,
                                     import_batch_id=uuid.uuid4(), idempotency_key=k or key(), **args)


def test_t43_exactly_one_opening_source_at_any_time(company, ceo, users, acc):  # noqa: F811
    assert opening_source_state(company.pk) == {"mode": None, "provisional_entries": 0, "historical_entries": 0,
                                                "invariant_ok": True}
    provisional(ceo, company, acc.office)
    state = opening_source_state(company.pk)
    assert (state["mode"], state["provisional_entries"], state["invariant_ok"]) == ("PROVISIONAL", 2, True)
    with as_user(ceo), pytest.raises(OpeningSourceConflict):  # история рядом с временными остатками — двойной учёт
        post(company, ceo, simple_lines(), entry_date=dt.date(2026, 3, 1), is_historical=True)
    assert opening_source_state(company.pk)["historical_entries"] == 0
    switch(ceo, company, history(acc.office))
    state = opening_source_state(company.pk)
    assert state == {"mode": "HISTORICAL", "provisional_entries": 0, "historical_entries": 3, "invariant_ok": True}
    with as_user(ceo), pytest.raises(OpeningSourceConflict):  # временный остаток после замены невозможен
        treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.bank.pk,
                                     amount=D("10.00"), entry_date=dt.date(2026, 12, 10), idempotency_key=key())
    assert OpeningSource.unscoped.filter(company=company).count() == 1


def test_switch_is_atomic_and_keeps_current_operations(company, ceo, users, acc):  # noqa: F811
    provisional(ceo, company, acc.office)
    with as_user(ceo):  # операция «2027 года» поверх временных остатков
        paid = treasury.pay_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk, amount=D("100.00"),
            counterparty_id=SUPPLIER, payment_request_id=uuid.uuid4(), operation_type="PAY_CASHIER",
            entry_date=business_today(), idempotency_key=key())
    assert bal(acc.office) == D("900.00")
    before = JournalEntry.unscoped.filter(company=company).count()

    # история не сходится с временными остатками (касса 900 вместо 1000) — откат целиком, ничего не изменилось
    with pytest.raises(OpeningSourceConflict) as exc:
        switch(ceo, company, history(acc.office, cash_total="900.00"))
    diff = exc.value.details["differences"]
    assert [(d["account"], d["before"][0], d["after"][0]) for d in diff] == [("1020", "900.00", "800.00")]
    assert JournalEntry.unscoped.filter(company=company).count() == before
    assert (bal(acc.office), opening_source_state(company.pk)["mode"]) == (D("900.00"), "PROVISIONAL")
    assert not JournalEntry.unscoped.filter(company=company, is_historical=True).exists()

    k = key()
    source = switch(ceo, company, history(acc.office), k=k)
    assert (source.mode, source.switched_by_id) == ("HISTORICAL", ceo.pk)
    assert switch(ceo, company, history(acc.office), k=k).pk == source.pk  # повтор — без второй замены
    assert JournalEntry.unscoped.filter(company=company, is_historical=True, reversal_of__isnull=True).count() == 3
    assert not JournalEntry.unscoped.filter(company=company, operation_type="OPENING_PROVISIONAL",
                                            status="POSTED").exists()
    paid.refresh_from_db()
    assert (paid.status, bal(acc.office)) == ("POSTED", D("900.00"))  # операция и остаток кассы сохранены
    with as_user(ceo):
        assert selectors.account_balance(company.pk, "1020").amount_base == D("900.00")
        assert selectors.account_balance(company.pk, "2010", counterparty_id=SUPPLIER).amount_base == D("150.00")
        assert selectors.account_balance(company.pk, "4020").amount_base == D("200.00")  # результат 2026 раскрыт
        tb = selectors.trial_balance(company.pk)
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)
    with pytest.raises(OpeningSourceConflict):  # вторая замена другим пакетом невозможна
        switch(ceo, company, history(acc.office))


def test_switch_reconciliation_entry_closes_difference(company, ceo, users, acc):  # noqa: F811
    provisional(ceo, company, acc.office)
    recon = [{"key": "r1", "entry_date": dt.date(2026, 12, 10), "description": "Необъяснённая разница истории",
              "lines": [Line("1020", "DEBIT", D("100.00"), money_account_id=acc.office.pk),
                        Line("3090", "CREDIT", D("100.00"))]}]
    switch(ceo, company, history(acc.office, cash_total="900.00"), reconciliation_entries=recon)
    entry = JournalEntry.unscoped.get(company=company, operation_type="HISTORY_RECONCILIATION")
    assert (entry.is_historical, entry.approved_by_id, bal(acc.office)) == (True, ceo.pk, D("1000.00"))
    assert opening_source_state(company.pk)["invariant_ok"] is True


def test_switch_requires_ceo_reason_and_backup(company, ceo, users, acc):  # noqa: F811
    provisional(ceo, company, acc.office)
    with pytest.raises(LedgerError):
        switch(users["ACCOUNTANT"], company, history(acc.office))
    for bad in ({"reason": " "}, {"backup_reference": ""}):
        with pytest.raises(LedgerError):
            switch(ceo, company, history(acc.office), **bad)
    with pytest.raises(OpeningSourceConflict):
        switch(ceo, company, [])
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"


def test_final_no_history_only_by_ceo_decision(company, ceo, users, acc):  # noqa: F811
    provisional(ceo, company, acc.office)
    with as_user(users["ACCOUNTANT"]), pytest.raises(LedgerError):
        finalize_without_history(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, reason="так проще")
    with as_user(ceo):
        with pytest.raises(LedgerError):
            finalize_without_history(company_id=company.pk, actor_id=ceo.pk, reason="")
        source = finalize_without_history(company_id=company.pk, actor_id=ceo.pk, reason="История не будет введена")
    assert source.mode == "FINAL_NO_HISTORY" and opening_source_state(company.pk)["invariant_ok"]
    with pytest.raises(OpeningSourceConflict):
        switch(ceo, company, history(acc.office))
    with as_user(ceo), pytest.raises(OpeningSourceConflict):
        post(company, ceo, simple_lines(), entry_date=dt.date(2026, 3, 1), is_historical=True)
    assert bal(acc.office) == D("1000.00")


def test_no_historical_posting_bypass_between_switch_and_year_close(company, ceo, users, acc):  # noqa: F811
    """Между заменой источника и закрытием 2026 года история пополняется только утверждёнными каналами."""
    from apps.ledger.services import approve_history_reconciliation

    provisional(ceo, company, acc.office)
    switch(ceo, company, history(acc.office))
    before = JournalEntry.unscoped.filter(company=company, is_historical=True).count()
    for user in (ceo, users["ACCOUNTANT"]):  # прямой вызов в обход каналов — даже директором
        with as_user(user), pytest.raises(OpeningSourceConflict):
            post(company, user, simple_lines(), entry_date=dt.date(2026, 3, 1), is_historical=True)
    assert JournalEntry.unscoped.filter(company=company, is_historical=True).count() == before
    with as_user(users["ACCOUNTANT"]), pytest.raises(LedgerError):  # сверку утверждает только директор
        approve_history_reconciliation(
            company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, reason="сам", idempotency_key=key(),
            items=[Line("1200", "DEBIT", D("10.00"), counterparty_id=uuid.uuid4(), project_id=uuid.uuid4())])
    with as_user(ceo):  # утверждённый канал работает
        entries = approve_history_reconciliation(
            company_id=company.pk, actor_id=ceo.pk, reason="Расхождение дебиторки на 31.12.2026",
            idempotency_key=key(),
            items=[Line("1200", "DEBIT", D("10.00"), counterparty_id=uuid.uuid4(), project_id=uuid.uuid4())])
    assert [e.operation_type for e in entries] == ["HISTORY_RECONCILIATION"]
    assert opening_source_state(company.pk)["invariant_ok"] is True


def test_d21_history_cannot_move_debt_between_suppliers(company, ceo, users, acc):  # noqa: F811
    """D-21: итог статьи 2010 совпадает, но долг перенесён на другого поставщика — замена отклоняется."""
    provisional(ceo, company, acc.office)
    other = uuid.uuid4()
    entries = history(acc.office)
    entries[2]["lines"][1] = Line("2010", "CREDIT", D("150.00"), counterparty_id=other)
    with pytest.raises(OpeningSourceConflict) as e:
        switch(ceo, company, entries)
    diff = e.value.details["differences"]
    assert {d["counterparty_id"] for d in diff} == {str(SUPPLIER), str(other)}
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"


def test_d21_history_cannot_move_cash_between_accounts_of_same_kind(company, ceo, users, acc):  # noqa: F811
    provisional(ceo, company, acc.office)
    second = acc.cashier_office if hasattr(acc, "cashier_office") else None
    with as_user(ceo):
        second = second or treasury.create_money_account(company_id=company.pk, actor_id=ceo.pk,
                                                         kind="OFFICE_CASH", name="Касса-2", currency="TJS",
                                                         responsible_user_id=None)
    entries = history(acc.office)
    entries[1]["lines"][0] = Line("1020", "DEBIT", D("200.00"), money_account_id=second.pk)
    with pytest.raises(OpeningSourceConflict):
        switch(ceo, company, entries)
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"

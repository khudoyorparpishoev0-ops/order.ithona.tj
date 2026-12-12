"""Инварианты главной книги L-01…L-10 (docs/LEDGER_IMPLEMENTATION_NOTES.md §5). Данные вымышленные."""
import datetime as dt

import pytest
from django.db import DatabaseError, connection, transaction

from apps.adjustments.testing import approved_adjustment as aa
from apps.core.context import company_context
from apps.core.rls import rls_context
from apps.ledger import selectors
from apps.ledger.chart import CHART, seed_chart
from apps.ledger.exceptions import (
    AlreadyReversed,
    IdempotencyConflict,
    InvalidLine,
    LedgerError,
    MissingAnalytics,
    OpeningSourceConflict,
    PeriodClosed,
    ReversalNotAllowed,
    UnbalancedEntry,
    UnknownAccount,
    UnknownOperationType,
)
from apps.ledger.models import Account, EntryLine, JournalEntry, OpeningSource
from apps.ledger.services import Line, close_period, post_opening_provisional, reopen_period, reverse_entry
from conftest import as_owner

from .helpers import DAY, D, post, simple_lines, uid

pytestmark = pytest.mark.django_db


def sql(query, params=None):
    with connection.cursor() as cur:
        cur.execute(query, params or [])
        return cur.fetchall() if cur.description else None


# ------------------------------------------------------------------ план счетов

def test_chart_seeded_on_company_creation(company):
    codes = set(Account.unscoped.filter(company=company).values_list("code", flat=True))
    assert codes == {c[0] for c in CHART}
    assert "1005" in codes
    assert seed_chart(company.pk) == 0  # идемпотентно
    conf = set(Account.unscoped.filter(company=company, is_confidential=True).values_list("code", flat=True))
    assert conf == {"1005", "1010", "2050", "2060", "3010"}


# ------------------------------------------------------------------ L-01

def test_l01_balanced_entry_posted(company, ceo):
    entry = post(company, ceo, simple_lines("1234.56"))
    lines = list(EntryLine.unscoped.filter(entry=entry).order_by("line_no"))
    assert entry.status == "POSTED" and entry.number == 1 and entry.fiscal_year == 2026
    assert [(ln.side, ln.amount, ln.amount_base) for ln in lines] == [
        ("DEBIT", D("1234.56"), D("1234.56")), ("CREDIT", D("1234.56"), D("1234.56"))]
    assert post(company, ceo).number == 2


def test_l01_unbalanced_rejected_by_service(company, ceo):
    lines = [Line("6010", "DEBIT", D("100.00"), expense_category_id=uid()),
             Line("2010", "CREDIT", D("99.99"), counterparty_id=uid())]
    with pytest.raises(UnbalancedEntry):
        post(company, ceo, lines)
    with pytest.raises(UnbalancedEntry):
        post(company, ceo, lines[:1])
    assert not JournalEntry.unscoped.filter(company=company).exists()


def test_l01_float_and_bad_lines_rejected(company, ceo):
    with pytest.raises(InvalidLine):
        post(company, ceo, [Line("6010", "DEBIT", 100.0, expense_category_id=uid()),
                            Line("2010", "CREDIT", D("100"), counterparty_id=uid())])
    with pytest.raises(InvalidLine):
        post(company, ceo, simple_lines("-5.00"))
    with pytest.raises(InvalidLine):
        post(company, ceo, simple_lines("1.005"))
    with pytest.raises(UnknownAccount):
        post(company, ceo, [Line("9999", "DEBIT", D("1")), Line("3090", "CREDIT", D("1"))])
    with pytest.raises(UnknownOperationType):
        post(company, ceo, op="MADE_UP")


def test_l01_foreign_currency_balance(company, ceo):
    cp = uid()
    # 100 USD по 10.90 = 1090 TJS; одновалютная проводка сбалансирована и в валюте
    lines = [Line("1210", "DEBIT", D("100.00"), "USD", fx_rate=D("10.90"), counterparty_id=cp),
             Line("2010", "CREDIT", D("100.00"), "USD", fx_rate=D("10.90"), counterparty_id=cp)]
    entry = post(company, ceo, lines, op="SUP_OFFSET")
    assert set(EntryLine.unscoped.filter(entry=entry).values_list("amount_base", flat=True)) == {D("1090.00")}
    bad = [Line("1210", "DEBIT", D("100.00"), "USD", amount_base=D("1090.00"), counterparty_id=cp),
           Line("2010", "CREDIT", D("90.00"), "USD", amount_base=D("1090.00"), counterparty_id=cp)]
    with pytest.raises(UnbalancedEntry):
        post(company, ceo, bad, op="SUP_OFFSET")
    with pytest.raises(InvalidLine):  # валютная строка без курса и эквивалента
        post(company, ceo, [Line("1210", "DEBIT", D("1"), "USD", counterparty_id=cp),
                            Line("2010", "CREDIT", D("1"), "USD", counterparty_id=cp)], op="SUP_OFFSET")


# ------------------------------------------------------------------ L-02

def _raw_entry(company, ceo, debit, credit):
    entry = JournalEntry.unscoped.create(
        company=company, number=999, fiscal_year=2026, entry_date=DAY, operation_type="CORRECTION",
        idempotency_key=f"raw-{uid()}", fingerprint="x", created_by=ceo)
    acc = {a.code: a for a in Account.unscoped.filter(company=company, code__in=["3090", "4020"])}
    rows = []
    if debit is not None:
        rows.append(EntryLine(company=company, entry=entry, line_no=1, account=acc["3090"], account_code="3090",
                              side="DEBIT", currency="TJS", amount=debit, fx_rate=1, amount_base=debit,
                              entry_date=DAY))
    if credit is not None:
        rows.append(EntryLine(company=company, entry=entry, line_no=2, account=acc["4020"], account_code="4020",
                              side="CREDIT", currency="TJS", amount=credit, fx_rate=1, amount_base=credit,
                              entry_date=DAY))
    EntryLine.unscoped.bulk_create(rows)
    JournalEntry.unscoped.filter(pk=entry.pk).update(lines_sealed=True)  # как делает сервис после записи строк
    return entry


@pytest.mark.parametrize("debit,credit", [(D("100.00"), D("90.00")), (D("100.00"), None), (None, None)])
def test_l02_db_trigger_rejects_unbalanced_bypassing_service(company, ceo, debit, credit):
    with pytest.raises(DatabaseError, match="unbalanced_entry"), transaction.atomic():
        _raw_entry(company, ceo, debit, credit)
        sql("SET CONSTRAINTS ALL IMMEDIATE")  # то же произойдёт при COMMIT


def test_l02_db_trigger_accepts_balanced(company, ceo):
    with transaction.atomic():
        _raw_entry(company, ceo, D("50.00"), D("50.00"))
        sql("SET CONSTRAINTS ALL IMMEDIATE")


def test_d15_posted_entry_is_sealed_against_new_lines_and_fake_reversal(company, ceo):
    """D-15: к проведённой проводке нельзя дописать строки; REVERSED — только со ссылкой на её собственное сторно;
    незапечатанная проводка не фиксируется."""
    entry, other = post(company, ceo), post(company, ceo)
    assert entry.lines_sealed
    line = EntryLine.unscoped.filter(entry=entry).first()
    for side in ("DEBIT", "CREDIT"):  # сбалансированная пара строк — всё равно изменение проведённого
        with pytest.raises(DatabaseError, match="immutable_row"), transaction.atomic():
            EntryLine.unscoped.create(
                company=company, entry=entry, line_no=10 + len(side), account=line.account,
                account_code=line.account_code, side=side, currency="TJS", amount=D("5.00"), fx_rate=1,
                amount_base=D("5.00"), entry_date=entry.entry_date)
    assert EntryLine.unscoped.filter(entry=entry).count() == 2
    with pytest.raises(DatabaseError, match="immutable_row"), transaction.atomic():
        sql("UPDATE ledger_journal_entry SET status = 'REVERSED', reversed_by_id = %s WHERE id = %s",
            [other.pk, entry.pk])
    with pytest.raises(DatabaseError, match="immutable_row"), transaction.atomic():  # «распечатать» нельзя
        sql("UPDATE ledger_journal_entry SET lines_sealed = false WHERE id = %s", [entry.pk])
    with pytest.raises(DatabaseError, match="unsealed_entry"), transaction.atomic():
        raw = JournalEntry.unscoped.create(
            company=company, number=998, fiscal_year=2026, entry_date=DAY, operation_type="CORRECTION",
            idempotency_key=f"raw-{uid()}", fingerprint="x", created_by=ceo)
        for i, side in enumerate(("DEBIT", "CREDIT"), start=1):
            EntryLine.unscoped.create(
                company=company, entry=raw, line_no=i, account=line.account, account_code=line.account_code,
                side=side, currency="TJS", amount=D("5.00"), fx_rate=1, amount_base=D("5.00"), entry_date=DAY)
        sql("SET CONSTRAINTS ALL IMMEDIATE")


def test_d10_confidential_entries_use_separate_number_series(company, ceo):
    """D-10: скрытые проводки директора не «съедают» номера общего ряда."""
    first = post(company, ceo)
    for _ in range(3):
        secret = post(company, ceo, [Line("3090", "DEBIT", D("5")), Line("2050", "CREDIT", D("5"))], op="CORRECTION")
    second = post(company, ceo)
    assert second.number - first.number == 1
    assert secret.is_confidential and secret.number > 1_000_000_000


@pytest.mark.parametrize("table", ["ledger_journal_entry", "ledger_account", "ledger_fiscal_period",
                                   "ledger_opening_source"])
def test_d16_app_role_has_no_delete_privilege(company, table):
    assert sql("SELECT has_table_privilege('fin_app', %s, 'DELETE')", [table])[0][0] is False


# ------------------------------------------------------------------ L-03

@pytest.mark.parametrize("statement", [
    "UPDATE ledger_journal_entry SET description = 'взлом' WHERE id = %s",
    "UPDATE ledger_journal_entry SET entry_date = '2020-01-01' WHERE id = %s",
    "UPDATE ledger_journal_entry SET status = 'REVERSED' WHERE id = %s",  # без reversed_by
    "DELETE FROM ledger_journal_entry WHERE id = %s",
    "UPDATE ledger_entry_line SET amount = 1, amount_base = 1 WHERE entry_id = %s",
    "UPDATE ledger_entry_line SET is_confidential = false WHERE entry_id = %s",
    "DELETE FROM ledger_entry_line WHERE entry_id = %s",
])
def test_l03_posted_entry_immutable_even_for_table_owner(company, ceo, statement):
    entry = post(company, ceo)
    with as_owner():  # действие владельца таблиц (вне RLS и без ограничений роли приложения)
        assert sql("SELECT current_user")[0][0] != "fin_app"
        with pytest.raises(DatabaseError, match="immutable_row"), transaction.atomic():
            sql(statement, [entry.pk])
    entry.refresh_from_db()
    assert entry.status == "POSTED" and EntryLine.unscoped.filter(entry=entry).count() == 2


def test_l03_orm_update_and_delete_rejected(company, ceo):
    entry = post(company, ceo)
    entry.description = "изменено"
    with pytest.raises(DatabaseError), transaction.atomic():
        entry.save()
    with pytest.raises(DatabaseError), transaction.atomic():
        EntryLine.unscoped.filter(entry=entry).delete()


def test_l03_reversed_entry_cannot_be_reposted_or_changed(company, ceo):
    entry = post(company, ceo)
    reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=aa(company, ceo),
                  idempotency_key="rev-1", reason="ошибка ввода", entry_date=DAY)
    with pytest.raises(DatabaseError, match="immutable_row"), transaction.atomic():
        sql("UPDATE ledger_journal_entry SET status='POSTED', reversed_by_id=NULL WHERE id=%s", [entry.pk])


# ------------------------------------------------------------------ L-04

def test_l04_idempotent_repeat_returns_same_entry(company, ceo):
    lines = simple_lines("77.00")
    first = post(company, ceo, lines, key="same-key")
    second = post(company, ceo, lines, key="same-key")
    assert first.pk == second.pk
    assert JournalEntry.unscoped.filter(company=company).count() == 1
    assert EntryLine.unscoped.filter(company=company).count() == 2


def test_l04_same_key_other_body_conflicts(company, ceo):
    cp, cat = uid(), uid()
    post(company, ceo, simple_lines("77.00", cp, cat), key="same-key")
    with pytest.raises(IdempotencyConflict):
        post(company, ceo, simple_lines("78.00", cp, cat), key="same-key")
    with pytest.raises(IdempotencyConflict):
        post(company, ceo, simple_lines("77.00", cp, cat), key="same-key", entry_date=DAY - dt.timedelta(days=1))
    assert JournalEntry.unscoped.filter(company=company).count() == 1


def test_l04_key_is_scoped_to_company(company, other_company, ceo, other_ceo):
    a = post(company, ceo, key="shared")
    with company_context(other_company.pk, other_ceo.pk, "CEO"):  # своя компания — свой контекст (RLS)
        b = post(other_company, other_ceo, key="shared")
    assert a.pk != b.pk


# ------------------------------------------------------------------ L-05

def test_l05_reversal_mirrors_and_marks_original(company, ceo):
    cp, cat = uid(), uid()
    entry = post(company, ceo, simple_lines("300.00", cp, cat))
    adj = aa(company, ceo)
    rev = reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=adj,
                        idempotency_key="rev-1", reason="неверная сумма", entry_date=DAY)
    entry.refresh_from_db()
    assert (entry.status, entry.reversed_by_id) == ("REVERSED", rev.pk)
    assert (rev.operation_type, rev.reversal_of_id, rev.adjustment_id, rev.status) == ("REVERSAL", entry.pk, adj,
                                                                                         "POSTED")
    mirrored = {(ln.account_code, ln.side, ln.amount) for ln in EntryLine.unscoped.filter(entry=rev)}
    assert mirrored == {("6010", "CREDIT", D("300.00")), ("2010", "DEBIT", D("300.00"))}
    with company_context(company.pk, ceo.pk, "CEO"):
        assert selectors.account_balance(company.pk, "2010", counterparty_id=cp).amount_base == D("0.00")
        assert selectors.account_balance(company.pk, "6010").amount_base == D("0.00")
    # повтор с тем же ключом — та же проводка; новое сторно — запрещено
    again = reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=adj,
                          idempotency_key="rev-1", reason="неверная сумма", entry_date=DAY)
    assert again.pk == rev.pk
    with pytest.raises(AlreadyReversed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=adj,
                      idempotency_key="rev-2", reason="ещё раз", entry_date=DAY)
    with pytest.raises(ReversalNotAllowed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=rev.pk, adjustment_id=adj,
                      idempotency_key="rev-3", reason="сторно сторно", entry_date=DAY)


def test_l05_reversal_requires_adjustment_and_reason(company, ceo):
    entry = post(company, ceo)
    with pytest.raises(ReversalNotAllowed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=None,
                      idempotency_key="rev-1", reason="без основания", entry_date=DAY)
    with pytest.raises(ReversalNotAllowed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=aa(company, ceo),
                      idempotency_key="rev-1", reason="  ", entry_date=DAY)
    entry.refresh_from_db()
    assert entry.status == "POSTED"


# ------------------------------------------------------------------ L-06

def test_l06_closed_period_rejects_and_reopen_allows(company, ceo, users):
    nov = (dt.date(2026, 11, 1), dt.date(2026, 11, 30))
    with company_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"), pytest.raises(LedgerError):
        close_period(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, period_type="MONTH",
                     start_date=nov[0], end_date=nov[1])
    with company_context(company.pk, ceo.pk, "CEO"):
        period = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=nov[0],
                              end_date=nov[1])
    with pytest.raises(PeriodClosed):
        post(company, ceo, entry_date=dt.date(2026, 11, 15))
    post(company, ceo, entry_date=dt.date(2026, 12, 1))  # открытый период
    # Решение №37: факт в закрытом периоде — проводка текущей датой, fact_date сохраняется
    fact = dt.date(2026, 11, 20)
    posting = selectors.posting_date_for(company.pk, fact, today=DAY)
    assert posting == DAY
    entry = post(company, ceo, entry_date=posting, fact_date=fact)
    assert (entry.entry_date, entry.fact_date) == (DAY, fact)
    assert selectors.posting_date_for(company.pk, dt.date(2026, 12, 5), today=DAY) == dt.date(2026, 12, 5)
    # повторное открытие: только CEO и только с причиной
    with company_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"), pytest.raises(LedgerError):
        reopen_period(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, period_id=period.pk, reason="хочу")
    with company_context(company.pk, ceo.pk, "CEO"):
        with pytest.raises(LedgerError):
            reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="")
        period = reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="пропущен документ")
    assert period.status == "REOPENED" and period.reopened_by_id == ceo.pk
    post(company, ceo, entry_date=dt.date(2026, 11, 15))
    with company_context(company.pk, ceo.pk, "CEO"):
        close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=nov[0], end_date=nov[1])
    with pytest.raises(PeriodClosed):
        post(company, ceo, entry_date=dt.date(2026, 11, 16))


def test_l06_reversal_of_entry_in_closed_period_goes_to_open_date(company, ceo):
    entry = post(company, ceo, entry_date=dt.date(2026, 11, 15))
    with company_context(company.pk, ceo.pk, "CEO"):
        close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=dt.date(2026, 11, 1),
                     end_date=dt.date(2026, 11, 30))
    with pytest.raises(PeriodClosed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=aa(company, ceo),
                      idempotency_key="r1", reason="ошибка", entry_date=dt.date(2026, 11, 20))
    rev = reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=aa(company, ceo),
                        idempotency_key="r2", reason="ошибка", entry_date=DAY)
    assert rev.entry_date == DAY


# ------------------------------------------------------------------ L-08

@pytest.mark.parametrize("lines", [
    [Line("6010", "DEBIT", D("10")), Line("2010", "CREDIT", D("10"), counterparty_id=uid())],
    [Line("6010", "DEBIT", D("10"), expense_category_id=uid()), Line("2010", "CREDIT", D("10"))],
    [Line("5010", "DEBIT", D("10"), project_id=uid()), Line("2010", "CREDIT", D("10"), counterparty_id=uid())],
    [Line("1200", "DEBIT", D("10"), counterparty_id=uid()),
     Line("4010", "CREDIT", D("10"), counterparty_id=uid(), project_id=uid())],
    [Line("1020", "DEBIT", D("10")), Line("3090", "CREDIT", D("10"))],
    [Line("1100", "DEBIT", D("10"), money_account_id=uid()), Line("3090", "CREDIT", D("10"))],
])
def test_l08_required_analytics(company, ceo, lines):
    with pytest.raises(MissingAnalytics):
        post(company, ceo, lines, op="CORRECTION")


def test_l08_unknown_budget_item_rejected_and_labor_allowed(company, ceo):
    cp, pr = uid(), uid()
    with pytest.raises(InvalidLine):
        post(company, ceo, [Line("5010", "DEBIT", D("10"), project_id=pr, budget_item="WAREHOUSE"),
                            Line("2010", "CREDIT", D("10"), counterparty_id=cp)])
    post(company, ceo, [Line("5010", "DEBIT", D("10"), project_id=pr, budget_item="LABOR"),
                        Line("2010", "CREDIT", D("10"), counterparty_id=cp)])


# ------------------------------------------------------------------ L-09

@pytest.mark.parametrize("code", ["2050", "2060", "3010"])
def test_l09_confidential_flag_computed_from_accounts(company, ceo, code):
    entry = post(company, ceo, [Line("3090", "DEBIT", D("500")), Line(code, "CREDIT", D("500"))], op="CORRECTION")
    assert entry.is_confidential is True
    assert set(EntryLine.unscoped.filter(entry=entry).values_list("is_confidential", flat=True)) == {True}
    plain = post(company, ceo)
    assert plain.is_confidential is False
    assert set(EntryLine.unscoped.filter(entry=plain).values_list("is_confidential", flat=True)) == {False}


def test_l09_selectors_hide_confidential_from_non_ceo(company, ceo, users):
    post(company, ceo, [Line("3090", "DEBIT", D("500")), Line("3010", "CREDIT", D("500"))], op="CORRECTION")
    with company_context(company.pk, ceo.pk, "CEO"):
        assert selectors.account_balance(company.pk, "3010").amount_base == D("500.00")
        assert "3010" in {r["code"] for r in selectors.trial_balance(company.pk)}
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        with company_context(company.pk, users[role].pk, role):
            assert selectors.account_balance(company.pk, "3010") == selectors.Balance()
            assert selectors.turnover(company.pk, "3010", DAY, DAY)["credit"] == selectors.Balance()
            tb = selectors.trial_balance(company.pk)
            assert not {"1005", "1010", "2050", "2060", "3010"} & {r["code"] for r in tb}
            # сторона 3090 конфиденциальной проводки тоже скрыта: по ней нельзя вычислить сумму
            assert selectors.account_balance(company.pk, "3090").amount_base == D("0.00")


# ------------------------------------------------------------------ L-10 (RLS под ролью fin_app)

def test_l10_rls_isolates_companies(company, other_company, ceo, other_ceo):
    mine = post(company, ceo)
    with company_context(other_company.pk, other_ceo.pk, "CEO"):
        theirs = post(other_company, other_ceo)
    with rls_context(company.pk, ceo.pk, "CEO"):
        assert sql("SELECT current_user")[0][0] == "fin_app"
        ids = {r[0] for r in sql("SELECT id FROM ledger_journal_entry")}
        assert mine.pk in ids and theirs.pk not in ids
        assert sql("SELECT count(*) FROM ledger_entry_line WHERE entry_id = %s", [theirs.pk])[0][0] == 0
        assert sql("SELECT count(DISTINCT company_id) FROM ledger_account")[0][0] == 1
        assert JournalEntry.unscoped.filter(pk=theirs.pk).first() is None  # даже без фильтра приложения
    # Строгий режим тестов подставляет компанию фикстуры при пустом контексте БД; здесь проверяется
    # именно пустой контекст, поэтому подстановка на время проверки отключается.
    default, connection._fin_default = getattr(connection, "_fin_default", None), None
    try:
        with rls_context(None, None, None):
            assert sql("SELECT current_user")[0][0] == "fin_app"
            assert sql("SELECT count(*) FROM ledger_journal_entry")[0][0] == 0
    finally:
        connection._fin_default = default


def test_l10_rls_hides_confidential_rows_from_non_ceo(company, ceo, users):
    secret = post(company, ceo, [Line("3090", "DEBIT", D("500")), Line("2050", "CREDIT", D("500"))], op="CORRECTION")
    plain = post(company, ceo)
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        with rls_context(company.pk, users[role].pk, role):
            ids = {r[0] for r in sql("SELECT id FROM ledger_journal_entry")}
            assert plain.pk in ids and secret.pk not in ids
            assert sql("SELECT count(*) FROM ledger_entry_line WHERE entry_id = %s", [secret.pk])[0][0] == 0
            codes = {r[0] for r in sql("SELECT code FROM ledger_account")}
            assert not {"1005", "1010", "2050", "2060", "3010"} & codes and "1020" in codes
    with rls_context(company.pk, ceo.pk, "CEO"):
        assert secret.pk in {r[0] for r in sql("SELECT id FROM ledger_journal_entry")}
        assert "1005" in {r[0] for r in sql("SELECT code FROM ledger_account")}


def test_l10_post_and_reverse_work_under_app_role(company, ceo, users):
    with rls_context(company.pk, ceo.pk, "CEO"):
        entry = post(company, ceo, [Line("3090", "DEBIT", D("500")), Line("3010", "CREDIT", D("500"))],
                     op="CORRECTION")
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=aa(company, ceo),
                      idempotency_key="r", reason="ошибка", entry_date=DAY)
    acc = users["ACCOUNTANT"]
    with rls_context(company.pk, acc.pk, "ACCOUNTANT"):
        post(company, acc)  # обычная проводка доступна
    # не-CEO: конфиденциальный счёт для него не существует — отказ до записи
    with pytest.raises(UnknownAccount), rls_context(company.pk, acc.pk, "ACCOUNTANT"):
        post(company, acc, [Line("3090", "DEBIT", D("5")), Line("3010", "CREDIT", D("5"))], op="CORRECTION")
    # и прямая вставка конфиденциальной строки отклоняется ограничительной политикой (WITH CHECK)
    with pytest.raises(DatabaseError, match="row-level security"), rls_context(company.pk, acc.pk, "ACCOUNTANT"):
        with transaction.atomic():
            sql(RAW_ENTRY, [uid(), company.pk, acc.pk, True])
    with rls_context(company.pk, acc.pk, "ACCOUNTANT"):
        sql(RAW_ENTRY, [uid(), company.pk, acc.pk, False])  # та же вставка без признака проходит политику
        sql("SET CONSTRAINTS ALL DEFERRED")
        transaction.set_rollback(True)
    assert JournalEntry.unscoped.filter(company=company, is_confidential=True, created_by=acc).count() == 0


RAW_ENTRY = """
INSERT INTO ledger_journal_entry (id, company_id, number, fiscal_year, entry_date, posted_at, operation_type, status,
  source_type, idempotency_key, fingerprint, description, created_by_id, is_confidential, is_historical,
  doc_confirmation)
VALUES (%s, %s, 777, 2026, '2026-12-10', now(), 'CORRECTION', 'POSTED', '', 'raw-' || gen_random_uuid(), 'x', '',
  %s, %s, false, 'NOT_APPLICABLE')
"""


def test_l10_cannot_write_into_foreign_company_under_rls(company, other_company, ceo):
    # план счетов чужой компании не виден — отказ ещё до записи
    with pytest.raises(UnknownAccount), rls_context(company.pk, ceo.pk, "CEO"):
        post(other_company, ceo)
    # прямая вставка в чужую компанию отклоняется политикой RLS
    with pytest.raises(DatabaseError, match="row-level security"), rls_context(company.pk, ceo.pk, "CEO"):
        with transaction.atomic():
            sql(RAW_ENTRY, [uid(), other_company.pk, ceo.pk, False])
    assert not JournalEntry.unscoped.filter(company=other_company).exists()


# ------------------------------------------------------------------ начальные остатки (T-09, часть ledger)

def test_opening_provisional_single_source(company, ceo, users):
    cp = uid()
    lines = [Line("1210", "DEBIT", D("1000"), counterparty_id=cp), Line("3090", "CREDIT", D("1000"))]
    kw = {"company_id": company.pk, "entry_date": DAY, "lines": lines, "scope_id": cp}
    with company_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"), pytest.raises(LedgerError):
        post_opening_provisional(actor_id=users["ACCOUNTANT"].pk, idempotency_key="open-1", **kw)
    with company_context(company.pk, ceo.pk, "CEO"):
        first = post_opening_provisional(actor_id=ceo.pk, idempotency_key="open-1", **kw)
        assert post_opening_provisional(actor_id=ceo.pk, idempotency_key="open-1", **kw).pk == first.pk
        with pytest.raises(OpeningSourceConflict):  # второй ввод по тому же объекту — двойной учёт
            post_opening_provisional(actor_id=ceo.pk, idempotency_key="open-2", **kw)
        # другой объект учёта — отдельная проводка
        other = uid()
        post_opening_provisional(
            company_id=company.pk, actor_id=ceo.pk, entry_date=DAY, idempotency_key="open-other", scope_id=other,
            lines=[Line("1210", "DEBIT", D("5"), counterparty_id=other), Line("3090", "CREDIT", D("5"))])
        # замена: сторно (без корректировки — своё основание) и новый ввод
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=first.pk, adjustment_id=None,
                      idempotency_key="open-rev", reason="замена временных остатков", entry_date=DAY)
        second = post_opening_provisional(actor_id=ceo.pk, idempotency_key="open-2", **kw)
        assert selectors.account_balance(company.pk, "1210", counterparty_id=cp).amount_base == D("1000.00")
        assert selectors.account_balance(company.pk, "3090").amount_base == D("1005.00")
    assert second.pk != first.pk


def test_opening_provisional_forbidden_with_historical_source(company, ceo):
    OpeningSource.unscoped.create(company=company, mode="HISTORICAL")
    with company_context(company.pk, ceo.pk, "CEO"), pytest.raises(OpeningSourceConflict):
        post_opening_provisional(
            company_id=company.pk, actor_id=ceo.pk, entry_date=DAY, idempotency_key="o", scope_id=uid(),
            lines=[Line("1210", "DEBIT", D("5"), counterparty_id=uid()), Line("3090", "CREDIT", D("5"))])

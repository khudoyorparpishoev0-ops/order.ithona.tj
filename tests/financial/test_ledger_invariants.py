"""Контрактные тесты главной книги (docs/LEDGER_IMPLEMENTATION_NOTES.md, инварианты docs/FINANCIAL_MODEL.md).

Пока apps.ledger.services не реализован (AGENT-02), модуль целиком ПРОПУСКАЕТСЯ — это не «пройдено».
Тесты написаны по контракту до реализации; расхождения имён с фактическим кодом исправляются
при первом прогоне после сдачи ledger, смысл проверок при этом не ослабляется.
"""

import datetime as dt
import threading
import uuid
from decimal import Decimal

import pytest

services = pytest.importorskip("apps.ledger.services", reason="apps.ledger ещё не реализован (AGENT-02, A2-01)")

from apps.ledger import exceptions as lex  # noqa: E402
from apps.ledger.models import JournalEntry, JournalLine  # noqa: E402
from apps.ledger.services import Line, post_entry, reverse_entry  # noqa: E402
from django.db import connection, connections, transaction  # noqa: E402
from django.db.utils import DatabaseError  # noqa: E402
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

DAY = dt.date(2027, 1, 11)
amounts = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("9999999.99"), places=2)
HYP = settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def _post(company, actor, amount, key=None, debit="1020", credit="3010", **kw):
    """Простейшая сбалансированная проводка: взнос директора в офисную кассу (Дт 1020 Кт 3010)."""
    return post_entry(
        company_id=company.pk,
        actor_id=actor.pk,
        operation_type=kw.pop("operation_type", "OWNER_CONTRIBUTION"),
        entry_date=kw.pop("entry_date", DAY),
        lines=[Line(account=debit, side="DEBIT", amount=amount), Line(account=credit, side="CREDIT", amount=amount)],
        idempotency_key=key or str(uuid.uuid4()),
        **kw,
    )


def _totals(company):
    with connection.cursor() as cur:
        cur.execute(
            "SELECT coalesce(sum(amount_base) FILTER (WHERE side='DEBIT'),0), "
            "coalesce(sum(amount_base) FILTER (WHERE side='CREDIT'),0) FROM ledger_journal_line WHERE company_id=%s",
            [company.pk],
        )
        return cur.fetchone()


@pytest.mark.django_db
@HYP
@given(batch=st.lists(amounts, min_size=1, max_size=8))
def test_ledger_always_balanced(company, ceo, batch):
    """INV: сумма дебета = сумме кредита по всей книге и по каждой проводке."""
    for a in batch:
        _post(company, ceo, a)
    d, c = _totals(company)
    assert d == c
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_journal_line WHERE company_id=%s GROUP BY entry_id "
            "HAVING sum(CASE side WHEN 'DEBIT' THEN amount_base ELSE -amount_base END) <> 0) q",
            [company.pk],
        )
        assert cur.fetchone()[0] == 0


@pytest.mark.django_db
@HYP
@given(a=amounts, delta=amounts)
def test_unbalanced_entry_rejected(company, ceo, a, delta):
    before = JournalEntry.objects.filter(company=company).count()
    with pytest.raises(lex.UnbalancedEntry):
        post_entry(
            company_id=company.pk,
            actor_id=ceo.pk,
            operation_type="OWNER_CONTRIBUTION",
            entry_date=DAY,
            lines=[Line(account="1020", side="DEBIT", amount=a + delta), Line(account="3010", side="CREDIT", amount=a)],
            idempotency_key=str(uuid.uuid4()),
        )
    assert JournalEntry.objects.filter(company=company).count() == before


@pytest.mark.django_db
def test_unbalanced_entry_rejected_by_database_itself(company, ceo):
    """Защита в глубину: несбалансированные строки нельзя записать и прямым SQL в обход сервиса."""
    e = _post(company, ceo, Decimal("100.00"))
    with pytest.raises(DatabaseError):
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "INSERT INTO ledger_journal_line "
                "(id, company_id, entry_id, account_id, side, amount, currency_id, amount_base) "
                "SELECT gen_random_uuid(), company_id, entry_id, account_id, side, 1, currency_id, 1 "
                "FROM ledger_journal_line WHERE entry_id=%s LIMIT 1",
                [e.pk],
            )
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.mark.django_db
@HYP
@given(a=amounts, repeats=st.integers(min_value=2, max_value=5))
def test_idempotent_repost_creates_single_entry(company, ceo, a, repeats):
    key = str(uuid.uuid4())
    ids = {_post(company, ceo, a, key=key).pk for _ in range(repeats)}
    assert len(ids) == 1
    assert JournalLine.objects.filter(entry_id=ids.pop()).count() == 2


@pytest.mark.django_db
def test_same_key_different_payload_is_conflict(company, ceo):
    key = str(uuid.uuid4())
    _post(company, ceo, Decimal("100.00"), key=key)
    with pytest.raises(lex.IdempotencyConflict):
        _post(company, ceo, Decimal("100.01"), key=key)


@pytest.mark.django_db
@HYP
@given(a=amounts)
def test_reversal_nets_to_zero_and_only_once(company, ceo, a):
    e = _post(company, ceo, a)
    adj = uuid.uuid4()
    r = reverse_entry(
        company_id=company.pk,
        actor_id=ceo.pk,
        entry_id=e.pk,
        adjustment_id=adj,
        idempotency_key=str(uuid.uuid4()),
        reason="проверка сторно",
    )
    with connection.cursor() as cur:
        cur.execute(
            "SELECT account_id, sum(CASE side WHEN 'DEBIT' THEN amount_base ELSE -amount_base END) "
            "FROM ledger_journal_line WHERE entry_id IN (%s, %s) GROUP BY account_id",
            [e.pk, r.pk],
        )
        assert all(row[1] == 0 for row in cur.fetchall())
    assert JournalLine.objects.filter(entry_id=e.pk).count() == 2  # исходная проводка не тронута
    with pytest.raises(lex.AlreadyReversed):
        reverse_entry(
            company_id=company.pk,
            actor_id=ceo.pk,
            entry_id=e.pk,
            adjustment_id=adj,
            idempotency_key=str(uuid.uuid4()),
            reason="повтор",
        )


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [1.1, 100.0, float("nan")])
def test_float_amount_rejected(company, ceo, bad):
    with pytest.raises((TypeError, ValueError)):
        _post(company, ceo, bad)


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [Decimal("0"), Decimal("-5.00"), Decimal("1.005")])
def test_non_positive_or_over_precise_amount_rejected(company, ceo, bad):
    with pytest.raises((ValueError, lex.UnbalancedEntry, DatabaseError)):
        _post(company, ceo, bad)


def test_money_columns_are_numeric_not_float():
    for model in (JournalLine,):
        for f in model._meta.get_fields():
            assert f.get_internal_type() != "FloatField", f.name
    with connection.cursor() as cur:
        cur.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND data_type IN ('real','double precision')"
        )
        assert cur.fetchall() == [], "в схеме БД есть столбцы с плавающей точкой"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE ledger_journal_line SET amount = amount + 1 WHERE entry_id = %s",
        "DELETE FROM ledger_journal_line WHERE entry_id = %s",
        "UPDATE ledger_journal_entry SET entry_date = '2026-01-01' WHERE id = %s",
        "DELETE FROM ledger_journal_entry WHERE id = %s",
    ],
)
def test_posted_entry_immutable_by_direct_sql(company, ceo, stmt):
    e = _post(company, ceo, Decimal("250.00"))
    with pytest.raises(DatabaseError):
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(stmt, [e.pk])


@pytest.mark.django_db
def test_unknown_account_and_operation_rejected(company, ceo):
    with pytest.raises(lex.UnknownAccount):
        _post(company, ceo, Decimal("1.00"), debit="9999")
    with pytest.raises(lex.UnknownOperationType):
        _post(company, ceo, Decimal("1.00"), operation_type="NO_SUCH_OPERATION")


@pytest.mark.django_db
def test_entries_are_company_isolated(company, other_company, ceo, other_ceo):
    from apps.core.rls import rls_context

    _post(other_company, other_ceo, Decimal("777.00"))
    with rls_context(company.pk, role="CEO"):
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM ledger_journal_line")
            assert cur.fetchone()[0] == 0


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_payments_cannot_double_spend(company, ceo):
    """T-34: в кассе 1000; 8 одновременных списаний по 300 — пройти могут не более трёх, остаток не отрицателен."""
    treasury = pytest.importorskip("apps.treasury.services", reason="apps.treasury ещё не реализован (AGENT-02)")
    _post(company, ceo, Decimal("1000.00"))
    barrier, results = threading.Barrier(8), []

    def pay():
        barrier.wait()
        try:
            post_entry(
                company_id=company.pk,
                actor_id=ceo.pk,
                operation_type="OWNER_WITHDRAWAL",
                entry_date=DAY,
                lines=[
                    Line(account="3010", side="DEBIT", amount=Decimal("300.00")),
                    Line(account="1020", side="CREDIT", amount=Decimal("300.00")),
                ],
                idempotency_key=str(uuid.uuid4()),
            )
            results.append("ok")
        except lex.InsufficientFunds:
            results.append("insufficient")
        except Exception as exc:  # noqa: BLE001 — фиксируем любой иной исход как провал теста
            results.append(repr(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=pay) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert set(results) <= {"ok", "insufficient"}, results
    assert results.count("ok") == 3
    with connection.cursor() as cur:
        cur.execute(
            "SELECT sum(CASE l.side WHEN 'DEBIT' THEN l.amount_base ELSE -l.amount_base END) "
            "FROM ledger_journal_line l "
            "JOIN ledger_account a ON a.id = l.account_id WHERE a.code='1020' AND l.company_id=%s",
            [company.pk],
        )
        assert cur.fetchone()[0] == Decimal("100.00")
    assert treasury is not None


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_same_idempotency_key_posts_once(company, ceo):
    key, barrier, out = str(uuid.uuid4()), threading.Barrier(6), []

    def run():
        barrier.wait()
        try:
            out.append(_post(company, ceo, Decimal("50.00"), key=key).pk)
        except Exception as exc:  # noqa: BLE001
            out.append(repr(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert len(set(out)) == 1, out
    assert JournalEntry.objects.filter(company=company).count() == 1

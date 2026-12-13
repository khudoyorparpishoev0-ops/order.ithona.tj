"""Независимая проверка главной книги (apps.ledger, AGENT-02) на настоящих моделях.

Источник требований: канон CLAUDE.md §1 (правила 1–4), docs/FINANCIAL_MODEL.md, решение директора №37.
Тесты автора модуля не используются. Данные вымышленные.
"""

import datetime as dt
import threading
import uuid
from decimal import Decimal

import pytest
from backend_fixtures import as_owner
from django.db import connection, connections, transaction
from django.db.utils import DatabaseError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.core.context import company_context
from apps.core.rls import rls_context
from apps.ledger import exceptions as lex
from apps.ledger import selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, close_period, post_entry, reopen_period, reverse_entry

D = Decimal
DAY = dt.date(2027, 1, 11)
amounts = st.decimals(min_value=D("0.01"), max_value=D("9999999.99"), places=2)
HYP = settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def _lines(amount, credit_amount=None):
    """Дт 6010 (административный расход) / Кт 2010 (поставщик): без денежных счетов."""
    return [
        Line(account="6010", side="DEBIT", amount=amount, expense_category_id=uuid.uuid4()),
        Line(
            account="2010",
            side="CREDIT",
            amount=amount if credit_amount is None else credit_amount,
            counterparty_id=uuid.uuid4(),
        ),
    ]


HUNDRED = D("100.00")


def _post(company, actor, amount=HUNDRED, key=None, lines=None, **kw):
    # Команда выполняется в контексте своей компании, как в приложении (строгий режим зеркалирует его в БД).
    with company_context(company.pk, user_id=actor.pk, role="CEO"):
        return _post_entry(company, actor, amount, key, lines, **kw)


def _post_entry(company, actor, amount, key, lines, **kw):
    return post_entry(
        company_id=company.pk,
        actor_id=actor.pk,
        operation_type=kw.pop("operation_type", "EXPENSE_RECOGNIZE"),
        entry_date=kw.pop("entry_date", DAY),
        lines=lines or _lines(amount),
        idempotency_key=key or str(uuid.uuid4()),
        **kw,
    )


def _as_ceo(company, ceo):
    return company_context(company.pk, user_id=ceo.pk, role="CEO")


def _unbalanced_entries(company) -> int:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_entry_line WHERE company_id=%s GROUP BY entry_id "
            "HAVING sum(CASE side WHEN 'DEBIT' THEN amount_base ELSE -amount_base END) <> 0 OR count(*) < 2) q",
            [company.pk],
        )
        return cur.fetchone()[0]


def _columns(cur, table, exclude):
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s "
        "ORDER BY ordinal_position",
        [table],
    )
    return ", ".join(c for (c,) in cur.fetchall() if c not in exclude)


def _raw_clone(cur, source_entry_id, debit_delta, keep_lines=2, seal=True):
    """Прямой SQL в обход сервиса: копия проводки с изменённой суммой дебета и заданным числом строк."""
    ecols = _columns(cur, "ledger_journal_entry", {"id", "number", "idempotency_key", "lines_sealed"})
    cur.execute(
        f"INSERT INTO ledger_journal_entry (id, number, idempotency_key, lines_sealed, {ecols}) "
        f"SELECT gen_random_uuid(), number + 500000, 'raw-' || gen_random_uuid(), false, {ecols} "
        "FROM ledger_journal_entry WHERE id = %s RETURNING id",
        [source_entry_id],
    )
    new_id = cur.fetchone()[0]
    lcols = _columns(cur, "ledger_entry_line", {"id", "entry_id", "amount", "amount_base"})
    cur.execute(
        f"INSERT INTO ledger_entry_line (id, entry_id, amount, amount_base, {lcols}) "
        "SELECT gen_random_uuid(), %s, amount + CASE side WHEN 'DEBIT' THEN %s ELSE 0 END, "
        f"amount_base + CASE side WHEN 'DEBIT' THEN %s ELSE 0 END, {lcols} "
        "FROM ledger_entry_line WHERE entry_id = %s ORDER BY line_no LIMIT %s",
        [new_id, debit_delta, debit_delta, source_entry_id, keep_lines],
    )
    if seal:
        cur.execute("UPDATE ledger_journal_entry SET lines_sealed = true WHERE id = %s", [new_id])
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return new_id


# ---------------------------------------------------------------- баланс

@pytest.mark.django_db
@HYP
@given(batch=st.lists(amounts, min_size=1, max_size=8))
def test_every_entry_and_whole_book_balanced(company, ceo, batch):
    for a in batch:
        _post(company, ceo, a)
    assert _unbalanced_entries(company) == 0
    with _as_ceo(company, ceo):
        tb = selectors.trial_balance(company.pk)
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)


@pytest.mark.django_db
@HYP
@given(a=amounts, delta=amounts)
def test_unbalanced_entry_rejected_by_service(company, ceo, a, delta):
    before = JournalEntry.unscoped.filter(company=company).count()
    with pytest.raises(lex.UnbalancedEntry):
        _post(company, ceo, lines=_lines(a + delta, credit_amount=a))
    assert JournalEntry.unscoped.filter(company=company).count() == before


@pytest.mark.django_db
def test_multicurrency_entry_balanced_in_base_currency(company, ceo):
    """Валютная строка: баланс проверяется в TJS; расхождение эквивалентов отклоняется."""
    cp = uuid.uuid4()
    ok = [
        Line(account="1210", side="DEBIT", amount=D("100.00"), currency="USD", amount_base=D("1090.00"),
             counterparty_id=cp),
        Line(account="2010", side="CREDIT", amount=D("1090.00"), counterparty_id=cp),
    ]
    e = _post(company, ceo, lines=ok, operation_type="SUP_OFFSET")
    line = EntryLine.unscoped.get(entry=e, currency="USD")
    assert line.amount_base == D("1090.00") and line.fx_rate == D("10.90000000")
    bad = [
        Line(account="1210", side="DEBIT", amount=D("100.00"), currency="USD", amount_base=D("1090.00"),
             counterparty_id=cp),
        Line(account="2010", side="CREDIT", amount=D("1090.01"), counterparty_id=cp),
    ]
    with pytest.raises(lex.UnbalancedEntry):
        _post(company, ceo, lines=bad, operation_type="SUP_OFFSET")


@pytest.mark.django_db
@pytest.mark.parametrize("as_app_role", [False, True], ids=["owner", "fin_app"])
@pytest.mark.parametrize(
    "delta,keep,expected",
    [
        (D("0.00"), 2, None),  # контроль: корректная копия проходит — значит, помощник пишет валидные строки
        (D("0.01"), 2, "unbalanced_entry"),
        (D("0.00"), 1, "unbalanced_entry"),
        (D("0.00"), 0, "unbalanced_entry"),
    ],
    ids=["balanced-control", "debit+0.01", "single-line", "no-lines"],
)
def test_database_itself_rejects_unbalanced_entry(company, ceo, as_app_role, delta, keep, expected):
    """Защита в глубину: несбалансированную проводку нельзя записать и прямым SQL."""
    src = _post(company, ceo, D("100.00"))

    def run():
        with transaction.atomic(), connection.cursor() as cur:
            _raw_clone(cur, src.pk, delta, keep)
            transaction.set_rollback(True)

    def go():
        if as_app_role:
            with rls_context(company.pk, role="CEO"):
                run()
        else:
            run()

    if expected is None:
        go()
    else:
        with pytest.raises(DatabaseError, match=expected):
            go()
    assert _unbalanced_entries(company) == 0


@pytest.mark.django_db
def test_database_rejects_unsealed_entry(company, ceo):
    """Проводка, строки которой не «запечатаны», не может быть зафиксирована (D-15)."""
    src = _post(company, ceo, D("100.00"))
    with pytest.raises(DatabaseError, match="unsealed_entry"):
        with transaction.atomic(), connection.cursor() as cur:
            _raw_clone(cur, src.pk, D("0.00"), 2, seal=False)


# ---------------------------------------------------------------- неизменяемость

MUTATIONS = [
    "UPDATE ledger_entry_line SET amount = amount + 1 WHERE entry_id = %s",
    "UPDATE ledger_entry_line SET amount_base = amount_base + 1 WHERE entry_id = %s",
    "UPDATE ledger_entry_line SET account_code = '6020' WHERE entry_id = %s",
    "DELETE FROM ledger_entry_line WHERE entry_id = %s",
    "UPDATE ledger_journal_entry SET entry_date = '2026-01-01' WHERE id = %s",
    "UPDATE ledger_journal_entry SET description = 'подмена' WHERE id = %s",
    "UPDATE ledger_journal_entry SET operation_type = 'OTHER_INCOME' WHERE id = %s",
    "UPDATE ledger_journal_entry SET idempotency_key = 'x' WHERE id = %s",
    "UPDATE ledger_journal_entry SET is_confidential = NOT is_confidential WHERE id = %s",
    "UPDATE ledger_journal_entry SET status = 'REVERSED' WHERE id = %s",
    "DELETE FROM ledger_journal_entry WHERE id = %s",
]


@pytest.mark.django_db
@pytest.mark.parametrize("as_app_role", [False, True], ids=["owner", "fin_app"])
@pytest.mark.parametrize("stmt", MUTATIONS)
def test_posted_entry_immutable_by_direct_sql(company, ceo, stmt, as_app_role):
    """Канон §1.3: UPDATE/DELETE проведённого запрещены и приложению, и владельцу таблиц (действует и для CEO)."""
    e = _post(company, ceo, D("250.00"))
    before = list(EntryLine.unscoped.filter(entry=e).order_by("line_no").values_list("account_code", "amount"))
    with pytest.raises(DatabaseError, match="immutable_row|permission denied"):
        if as_app_role:
            with rls_context(company.pk, role="CEO"), transaction.atomic(), connection.cursor() as cur:
                cur.execute(stmt, [e.pk])
        else:
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(stmt, [e.pk])
    e2 = JournalEntry.unscoped.get(pk=e.pk)
    assert (e2.status, e2.entry_date, e2.description, e2.operation_type) == ("POSTED", DAY, "", "EXPENSE_RECOGNIZE")
    assert list(EntryLine.unscoped.filter(entry=e).order_by("line_no").values_list("account_code", "amount")) == before


@pytest.mark.django_db
@pytest.mark.parametrize("table", ["ledger_entry_line", "ledger_journal_entry"])
def test_truncate_denied_for_app_role(company, ceo, table):
    _post(company, ceo)
    with pytest.raises(DatabaseError, match="permission denied"):
        with rls_context(company.pk, role="CEO"), transaction.atomic(), connection.cursor() as cur:
            cur.execute(f"TRUNCATE {table} CASCADE")
    assert EntryLine.unscoped.filter(company=company).count() == 2


APPEND_ONLY = ["ledger_entry_line", "ledger_journal_entry", "audit_event", "core_fx_rate",
               "treasury_reservation_event", "treasury_cash_reconciliation", "treasury_fx_exchange"]


@pytest.mark.django_db
def test_truncate_guarded_even_for_table_owner():
    """«Действует и для CEO»: журнальные строки не должны исчезать и под ролью-владельцем (миграции, обслуживание).
    Построчные триггеры неизменяемости на TRUNCATE не срабатывают — нужен триггер уровня оператора BEFORE TRUNCATE.
    Отдельной пробой подтверждено: `TRUNCATE ledger_entry_line` под fin_owner выполняется (12.12.2026)."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE NOT t.tgisinternal AND (t.tgtype & 32) = 32"  # бит TRUNCATE
        )
        guarded = {r[0] for r in cur.fetchall()}
    assert set(APPEND_ONLY) <= guarded, f"нет защиты от TRUNCATE: {sorted(set(APPEND_ONLY) - guarded)}"


@pytest.mark.django_db
def test_lines_cannot_be_appended_to_posted_entry(company, ceo):
    """Проведённая проводка неизменяема целиком: дописать к ней сбалансированную пару строк — тоже изменение."""
    e = _post(company, ceo, D("100.00"))
    count = None
    try:
        with rls_context(company.pk, role="CEO"), transaction.atomic(), connection.cursor() as cur:
            lcols = _columns(cur, "ledger_entry_line", {"id", "line_no"})
            cur.execute(
                f"INSERT INTO ledger_entry_line (id, line_no, {lcols}) "
                f"SELECT gen_random_uuid(), line_no + 10, {lcols} FROM ledger_entry_line WHERE entry_id = %s",
                [e.pk],
            )
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cur.execute("SELECT count(*) FROM ledger_entry_line WHERE entry_id = %s", [e.pk])
            count = cur.fetchone()[0]
            transaction.set_rollback(True)
    except DatabaseError:
        return
    assert count == 2, f"в проведённой проводке стало {count} строк: оборот счетов изменён задним числом"


@pytest.mark.django_db
def test_reversed_mark_requires_real_reversal(company, ceo):
    """Пометка «сторнирована» допустима только вместе со сторнирующей проводкой этой же операции."""
    e, other = _post(company, ceo, D("100.00")), _post(company, ceo, D("5.00"))
    try:
        with rls_context(company.pk, role="CEO"), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "UPDATE ledger_journal_entry SET status = 'REVERSED', reversed_by_id = %s WHERE id = %s",
                [other.pk, e.pk],
            )
            transaction.set_rollback(True)
    except DatabaseError:
        return
    pytest.fail("проводка помечена сторнированной ссылкой на постороннюю проводку (reversal_of другой)")


def test_money_columns_are_numeric_not_float():
    for model in (EntryLine, JournalEntry):
        for f in model._meta.get_fields():
            assert f.get_internal_type() != "FloatField", f.name


@pytest.mark.django_db
def test_schema_has_no_float_columns_and_money_precision_is_canonical():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND data_type IN ('real','double precision')"
        )
        assert cur.fetchall() == [], "в схеме БД есть столбцы с плавающей точкой"
        cur.execute(
            "SELECT column_name, numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='ledger_entry_line' "
            "AND column_name IN ('amount','amount_base','fx_rate')"
        )
        assert {c: (p, s) for c, p, s in cur.fetchall()} == {
            "amount": (20, 2),
            "amount_base": (20, 2),
            "fx_rate": (20, 8),
        }


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [1.1, 100.0, float("nan")])
def test_float_amount_rejected(company, ceo, bad):
    with pytest.raises(lex.InvalidLine):
        _post(company, ceo, bad)


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [D("0"), D("-5.00"), D("1.005"), D("NaN"), D("Infinity")])
def test_zero_negative_overprecise_amount_rejected(company, ceo, bad):
    with pytest.raises(lex.LedgerError):
        _post(company, ceo, bad)
    assert JournalEntry.unscoped.filter(company=company).count() == 0


@pytest.mark.django_db
def test_unknown_account_operation_and_missing_analytics_rejected(company, ceo):
    with pytest.raises(lex.UnknownAccount):
        _post(company, ceo, lines=[Line("9999", "DEBIT", D("1.00")), Line("3090", "CREDIT", D("1.00"))])
    with pytest.raises(lex.UnknownOperationType):
        _post(company, ceo, operation_type="NO_SUCH_OPERATION")
    with pytest.raises(lex.MissingAnalytics):
        _post(company, ceo, lines=[Line("6010", "DEBIT", D("1.00")), Line("3090", "CREDIT", D("1.00"))])
    with pytest.raises(lex.MissingAnalytics):  # 5020 без статьи бюджета (решение №8: LABOR)
        _post(company, ceo, lines=[Line("5020", "DEBIT", D("1.00"), project_id=uuid.uuid4()),
                                   Line("3090", "CREDIT", D("1.00"))])


@pytest.mark.django_db
def test_chart_matches_canon(company):
    """Счета 1110 и 4040 директором не утверждены — в плане счетов их быть не должно; 1005 — есть."""
    from apps.ledger.models import Account

    codes = set(Account.unscoped.filter(company=company).values_list("code", flat=True))
    assert not codes & {"1110", "4040"}
    assert len(codes) == 34 and {"1005", "1010", "1020", "1030", "1040", "1100", "1210", "2010", "3090"} <= codes
    conf = set(Account.unscoped.filter(company=company, is_confidential=True).values_list("code", flat=True))
    assert conf == {"1005", "1010", "2050", "2060", "3010"}


# ---------------------------------------------------------------- идемпотентность

@pytest.mark.django_db
@HYP
@given(a=amounts, repeats=st.integers(min_value=2, max_value=5))
def test_idempotent_repost_creates_single_entry(company, ceo, a, repeats):
    key, lines = str(uuid.uuid4()), _lines(a)
    ids = {_post(company, ceo, key=key, lines=lines).pk for _ in range(repeats)}
    assert len(ids) == 1
    assert EntryLine.unscoped.filter(entry_id=ids.pop()).count() == 2


@pytest.mark.django_db
def test_same_key_different_payload_is_conflict(company, ceo):
    key, lines = str(uuid.uuid4()), _lines(D("100.00"))
    _post(company, ceo, key=key, lines=lines)
    other = [Line(lines[0].account, "DEBIT", D("100.01"), expense_category_id=lines[0].expense_category_id),
             Line(lines[1].account, "CREDIT", D("100.01"), counterparty_id=lines[1].counterparty_id)]
    with pytest.raises(lex.IdempotencyConflict):
        _post(company, ceo, key=key, lines=other)
    with pytest.raises(lex.IdempotencyConflict):
        _post(company, ceo, key=key, lines=lines, entry_date=DAY + dt.timedelta(days=1))
    assert JournalEntry.unscoped.filter(company=company).count() == 1


@pytest.mark.django_db
def test_idempotency_key_is_scoped_by_company(company, other_company, ceo, other_ceo):
    key = str(uuid.uuid4())
    a, b = _post(company, ceo, key=key), _post(other_company, other_ceo, key=key)
    assert a.pk != b.pk and a.company_id != b.company_id


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_same_idempotency_key_posts_once(company, ceo):
    """Одновременный повтор одного ключа: проводка одна; проигравшие получают её же либо явный конфликт."""
    key, lines, barrier, out = str(uuid.uuid4()), _lines(D("50.00")), threading.Barrier(6), []

    def run():
        barrier.wait()
        try:
            with transaction.atomic():
                out.append(str(_post(company, ceo, key=key, lines=lines).pk))
        except lex.IdempotencyConflict:
            out.append("conflict")
        except Exception as exc:  # noqa: BLE001 — любой иной исход — провал
            out.append(repr(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    entries = list(JournalEntry.unscoped.filter(company=company).values_list("pk", flat=True))
    assert len(entries) == 1
    assert set(out) <= {str(entries[0]), "conflict"}, out
    assert str(entries[0]) in out
    assert EntryLine.unscoped.filter(company=company).count() == 2


# ---------------------------------------------------------------- сторно

def _reverse(company, ceo, entry, reason="проверка сторно"):
    """Сторно штатным путём: запрос корректировки → утверждение CEO. Возвращает (корректировка, сторно)."""
    from security.world import adjust

    adj = adjust(company, ceo, "journal_entry", entry.pk, reason=reason)
    return adj, JournalEntry.unscoped.get(pk=adj.reversal_entry_id)


@pytest.mark.django_db
@HYP
@given(a=amounts)
def test_reversal_nets_to_zero_and_only_once(company, ceo, a):
    from security.world import adjust

    from apps.adjustments import exceptions as aex

    e = _post(company, ceo, a)
    adj, r = _reverse(company, ceo, e)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT account_code, sum(CASE side WHEN 'DEBIT' THEN amount_base ELSE -amount_base END) "
            "FROM ledger_entry_line WHERE entry_id IN (%s, %s) GROUP BY account_code",
            [e.pk, r.pk],
        )
        assert all(row[1] == 0 for row in cur.fetchall())
    assert EntryLine.unscoped.filter(entry_id=e.pk).count() == 2  # строки исходной проводки не тронуты
    e2 = JournalEntry.unscoped.get(pk=e.pk)
    assert (e2.status, e2.reversed_by_id) == ("REVERSED", r.pk)
    assert (r.operation_type, r.reversal_of_id, r.adjustment_id) == ("REVERSAL", e.pk, adj.pk)
    assert adj.status == "POSTED"
    with pytest.raises(aex.NotAdjustable):  # повторное сторно
        adjust(company, ceo, "journal_entry", e.pk, reason="повтор")
    with pytest.raises(aex.NotAdjustable):  # сторно сторно
        adjust(company, ceo, "journal_entry", r.pk, reason="сторно сторно")
    with pytest.raises(lex.LedgerError):  # проведённая корректировка второй раз не используется
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=e.pk, adjustment_id=adj.pk,
                      idempotency_key=str(uuid.uuid4()), reason="повтор")


@pytest.mark.django_db
def test_reversal_requires_approved_adjustment_and_reason(company, ceo):
    from security.world import as_user, tkey

    from apps.adjustments import services as adjs

    e = _post(company, ceo)
    with pytest.raises(lex.ReversalNotAllowed):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=e.pk, adjustment_id=None,
                      idempotency_key=str(uuid.uuid4()), reason="без корректировки")
    with pytest.raises(lex.LedgerError):  # несуществующая корректировка
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=e.pk, adjustment_id=uuid.uuid4(),
                      idempotency_key=str(uuid.uuid4()), reason="выдуманная корректировка")
    with as_user(ceo):
        for reason in ("", "   "):
            with pytest.raises(lex.LedgerError):
                adjs.request_adjustment(company_id=company.pk, actor_id=ceo.pk, target_type="journal_entry",
                                        target_id=e.pk, reason=reason, idempotency_key=tkey())
        req = adjs.request_adjustment(company_id=company.pk, actor_id=ceo.pk, target_type="journal_entry",
                                      target_id=e.pk, reason="запрошена, не утверждена", idempotency_key=tkey())
    with pytest.raises(lex.AdjustmentNotApproved):  # запрошенная, но не утверждённая
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=e.pk, adjustment_id=req.pk,
                      idempotency_key=str(uuid.uuid4()), reason="в обход директора")
    assert JournalEntry.unscoped.get(pk=e.pk).status == "POSTED"
    assert JournalEntry.unscoped.filter(company=company).count() == 1


@pytest.mark.django_db
def test_reversal_is_idempotent_by_key(company, ceo):
    from security.world import as_user

    from apps.adjustments import services as adjs

    e = _post(company, ceo)
    adj, r = _reverse(company, ceo, e)
    with as_user(ceo):  # повторное утверждение — без новой проводки
        again = adjs.approve_adjustment(company_id=company.pk, actor_id=ceo.pk, adjustment_id=adj.pk)
    assert again.reversal_entry_id == r.pk
    assert JournalEntry.unscoped.filter(company=company).count() == 2


@pytest.mark.django_db
def test_reversal_of_foreign_company_entry_not_found(company, other_company, ceo, other_ceo):
    foreign = _post(other_company, other_ceo)
    with pytest.raises(lex.LedgerError):
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=foreign.pk, adjustment_id=uuid.uuid4(),
                      idempotency_key=str(uuid.uuid4()), reason="чужая")
    with as_owner():  # наблюдатель проверяет чужую проводку вне RLS
        assert JournalEntry.unscoped.get(pk=foreign.pk).status == "POSTED"


# ---------------------------------------------------------------- периоды и fact_date (№37)

JAN = (dt.date(2026, 10, 1), dt.date(2026, 10, 31))


@pytest.mark.django_db
def test_closed_period_blocks_posting_and_reversal(company, ceo):
    e = _post(company, ceo, entry_date=dt.date(2026, 10, 20))
    with _as_ceo(company, ceo):
        period = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=JAN[0],
                              end_date=JAN[1])
    assert period.status == "CLOSED"
    for day in (JAN[0], dt.date(2026, 10, 15), JAN[1]):
        with pytest.raises(lex.PeriodClosed):
            _post(company, ceo, entry_date=day)
    with pytest.raises(lex.LedgerError):  # сторно датой закрытого периода тоже запрещено
        reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=e.pk, adjustment_id=uuid.uuid4(),
                      idempotency_key=str(uuid.uuid4()), reason="в закрытом", entry_date=dt.date(2026, 10, 25))
    # штатное сторно операции закрытого периода проводится текущим днём; закрытый период не меняется
    from apps.ledger.services import business_today

    _, r = _reverse(company, ceo, e)
    assert r.entry_date == business_today() and JournalEntry.unscoped.get(pk=e.pk).entry_date == dt.date(2026, 10, 20)
    _post(company, ceo, entry_date=dt.date(2026, 11, 1))  # соседние открытые периоды не затронуты
    _post(company, ceo, entry_date=dt.date(2026, 9, 30))


@pytest.mark.django_db
def test_fact_date_in_closed_period_goes_to_open_period_keeping_fact_date(company, ceo):
    """Решение №37: период fact_date закрыт → проводка в текущем открытом периоде, fact_date сохраняется."""
    fact, today = dt.date(2026, 10, 20), dt.date(2026, 11, 3)
    assert selectors.posting_date_for(company.pk, fact, today=today) == fact
    with _as_ceo(company, ceo):
        close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=JAN[0], end_date=JAN[1])
    posting = selectors.posting_date_for(company.pk, fact, today=today)
    assert posting == today
    e = _post(company, ceo, entry_date=posting, fact_date=fact)
    e = JournalEntry.unscoped.get(pk=e.pk)
    assert (e.entry_date, e.fact_date) == (today, fact)
    assert selectors.posting_date_for(company.pk, dt.date(2027, 3, 1), today=today) == today  # будущая дата


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_only_ceo_closes_and_reopens_month(company, users, role):
    ceo, user = users["CEO"], users[role]
    with company_context(company.pk, user_id=user.pk, role=role):
        with pytest.raises(lex.LedgerError):
            close_period(company_id=company.pk, actor_id=user.pk, period_type="MONTH", start_date=JAN[0],
                         end_date=JAN[1])
    with _as_ceo(company, ceo):
        period = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=JAN[0],
                              end_date=JAN[1])
    with company_context(company.pk, user_id=user.pk, role=role):
        with pytest.raises(lex.LedgerError):
            reopen_period(company_id=company.pk, actor_id=user.pk, period_id=period.pk, reason="хочу")
    with pytest.raises(lex.PeriodClosed):
        _post(company, ceo, entry_date=dt.date(2026, 10, 5))


@pytest.mark.django_db
def test_reopen_requires_reason_and_is_recorded(company, ceo):
    from apps.audit.models import AuditEvent

    with _as_ceo(company, ceo):
        period = close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=JAN[0],
                              end_date=JAN[1])
        for reason in ("", "  "):
            with pytest.raises(lex.LedgerError):
                reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason=reason)
        period = reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="исправление акта")
    assert (period.status, period.reopen_reason, period.reopened_by_id) == ("REOPENED", "исправление акта", ceo.pk)
    _post(company, ceo, entry_date=dt.date(2026, 10, 5))
    actions = set(AuditEvent.objects.filter(company_id=company.pk).values_list("action", flat=True))
    assert {"ledger.period_closed", "ledger.period_reopened", "ledger.entry_posted"} <= actions


# ---------------------------------------------------------------- изоляция и конфиденциальность (БД + селекторы)

@pytest.mark.django_db
def test_entries_are_company_isolated(company, other_company, ceo, other_ceo):
    _post(other_company, other_ceo, D("777.00"))
    with rls_context(company.pk, role="CEO"), connection.cursor() as cur:
        for table in ("ledger_entry_line", "ledger_journal_entry"):
            cur.execute(f"SELECT count(*) FROM {table}")
            assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(DISTINCT company_id) FROM ledger_account")
        assert cur.fetchone()[0] == 1


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["2050", "2060", "3010"])
@pytest.mark.parametrize("role", ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_entry_touching_confidential_account_is_hidden_entirely(company, users, code, role):
    """Канон §6a: проводка, затрагивающая конфиденциальный счёт, конфиденциальна целиком — включая её
    «обычную» строку (здесь 6010). Проверка и на уровне БД (RLS), и через селекторы."""
    ceo, cat = users["CEO"], uuid.uuid4()
    e = _post(company, ceo, lines=[Line("6010", "DEBIT", D("431.17"), expense_category_id=cat),
                                   Line(code, "CREDIT", D("431.17"))], operation_type="DIR_PAID_FOR_COMPANY")
    assert JournalEntry.unscoped.get(pk=e.pk).is_confidential
    assert EntryLine.unscoped.filter(entry=e, is_confidential=True).count() == 2
    with rls_context(company.pk, user_id=users[role].pk, role=role):
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM ledger_journal_entry")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM ledger_entry_line")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM ledger_account WHERE code IN ('1005','1010','2050','2060','3010')")
            assert cur.fetchone()[0] == 0
        assert selectors.account_balance(company.pk, code).amount_base == 0
        assert selectors.account_balance(company.pk, "6010").amount_base == 0
        tb = selectors.trial_balance(company.pk)
        assert not {r["code"] for r in tb} & {"1005", "1010", "2050", "2060", "3010"}
        assert all(r["debit"] == 0 and r["credit"] == 0 for r in tb)
    with rls_context(company.pk, user_id=ceo.pk, role="CEO"):
        assert selectors.account_balance(company.pk, code).amount_base == D("431.17")

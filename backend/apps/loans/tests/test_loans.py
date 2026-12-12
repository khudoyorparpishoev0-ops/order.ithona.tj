"""Займы: получение — не доход, погашение основного долга — не расход, проценты начисляются независимо от
уплаты; модуль существует только для директора. Данные вымышленные."""
import datetime as dt
import uuid

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.loans import selectors, services
from apps.loans.models import Loan, LoanOperation
from apps.requests.tests.conftest import TODAY, D, as_user, bal
from conftest import client_for

START = TODAY - dt.timedelta(days=100)


def key():
    return f"k-{uuid.uuid4()}"


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": key()}


def make_loan(env, **extra):
    data = {"lender": "Банк «Тестовый»", "lender_kind": "BANK", "principal": D("36500.00"), "currency": "TJS",
            "interest_method": "SIMPLE", "interest_rate": D("10"), "issued_at": START,
            "due_date": TODAY + dt.timedelta(days=265)}
    data.update(extra)
    with as_user(env.ceo):
        loan, _ = services.create_loan(data, key())
    return loan


def saldo(env, code, loan=None, **kw):
    with as_user(env.ceo):
        extra = {"loan_id": loan.pk} if loan else {}
        return ledger_selectors.account_balance(env.company.pk, code, **extra, **kw).amount_base


def turnover(env, code_prefix):
    rows = EntryLine.unscoped.filter(company=env.company, account__code__startswith=code_prefix)
    return sum((r.amount_base for r in rows), D("0.00"))


def test_loan_lifecycle_postings(env):
    loan = make_loan(env)
    assert not JournalEntry.unscoped.filter(company=env.company, source_type="loan").exists()  # договор — не проводка
    income_before = turnover(env, "4")
    with as_user(env.ceo):
        k = key()
        body = {"amount": D("36500.00"), "money_account_id": env.acc.bank.pk, "received_on": START}
        loan, op, created = services.draw_down(loan.pk, body, k)
        _, again, created2 = services.draw_down(loan.pk, body, k)  # повтор с тем же ключом
        assert created and not created2 and again.pk == op.pk
        with pytest.raises(DomainError) as exc:
            services.draw_down(loan.pk, {**body, "amount": D("0.01")}, key())
        assert exc.value.code == "exceeds_principal"
    assert op.entry.operation_type == "LOAN_RECEIVE"
    assert bal(env.acc.bank) == D("86500.00") and saldo(env, "2040", loan) == D("36500.00")
    assert turnover(env, "4") == income_before  # получение займа — не доход

    # проценты: 36 500 × 10 % × 30 / 365 = 300,00 — начисляются без движения денег
    to = START + dt.timedelta(days=30)
    with as_user(env.ceo):
        assert selectors.suggested_interest(Loan.objects.get(pk=loan.pk), to) == (D("300.00"), START)
        with pytest.raises(DomainError) as exc:  # уплатить можно только начисленное
            services.repay(loan.pk, {"interest_amount": D("1.00"), "money_account_id": env.acc.bank.pk}, key())
        assert exc.value.code == "exceeds_accrued_interest"
        k = key()
        loan, acc, _ = services.accrue_interest(loan.pk, {"accrue_to": to}, k)
        _, same, created = services.accrue_interest(loan.pk, {"accrue_to": to}, k)
        assert not created and same.pk == acc.pk
        with pytest.raises(DomainError) as exc:  # за тот же период второй раз не начисляется
            services.accrue_interest(loan.pk, {"accrue_to": to}, key())
        assert exc.value.code == "already_accrued"
    assert (acc.amount, acc.entry.operation_type, acc.period_from) == (D("300.00"), "LOAN_INTEREST_ACCRUE", START)
    assert (saldo(env, "6030", loan), saldo(env, "2041", loan)) == (D("300.00"), D("300.00"))
    assert bal(env.acc.bank) == D("86500.00")

    expense_before = turnover(env, "5") + turnover(env, "6")
    with as_user(env.ceo):
        k = key()
        body = {"principal_amount": D("10000.00"), "interest_amount": D("300.00"),
                "money_account_id": env.acc.bank.pk, "paid_on": to}
        loan, ops, _ = services.repay(loan.pk, body, k)
        _, again, created = services.repay(loan.pk, body, k)
        assert not created and {o.pk for o in again} == {o.pk for o in ops}
        with pytest.raises(DomainError) as exc:
            services.repay(loan.pk, {"principal_amount": D("26500.01"), "money_account_id": env.acc.bank.pk}, key())
        assert exc.value.code == "exceeds_outstanding"
    assert {o.entry.operation_type for o in ops} == {"LOAN_PRINCIPAL_PAY", "LOAN_INTEREST_PAY"}
    assert bal(env.acc.bank) == D("76200.00")
    assert (saldo(env, "2040", loan), saldo(env, "2041", loan)) == (D("26500.00"), D("0.00"))
    assert turnover(env, "5") + turnover(env, "6") == expense_before  # погашение — не расход
    loan = Loan.unscoped.get(pk=loan.pk)
    assert (loan.outstanding_principal, loan.interest_due) == (D("26500.00"), D("0.00"))
    assert (loan.principal_base, loan.interest_base) == (D("26500.00"), D("0.00"))

    # следующий период: остаток 26 500 × 10 % × 20 / 365 = 145,21
    with as_user(env.ceo):
        loan, acc2, _ = services.accrue_interest(loan.pk, {"accrue_to": to + dt.timedelta(days=20)}, key())
    assert acc2.amount == D("145.21") and saldo(env, "2041", loan) == D("145.21")
    for entry in JournalEntry.unscoped.filter(company=env.company, source_type="loan"):
        assert entry.source_id == loan.pk
        assert all(ln.loan_id == loan.pk for ln in EntryLine.unscoped.filter(entry=entry).exclude(
            account__code__in=("1020", "1030")))


def test_simple_interest_follows_balance_changes_inside_period(env):
    loan = make_loan(env, principal=D("73000.00"))
    with as_user(env.ceo):
        services.draw_down(loan.pk, {"amount": D("36500.00"), "money_account_id": env.acc.bank.pk,
                                     "received_on": START}, key())
        services.draw_down(loan.pk, {"amount": D("36500.00"), "money_account_id": env.acc.bank.pk,
                                     "received_on": START + dt.timedelta(days=10)}, key())
        # 10 дней × 36 500 + 20 дней × 73 000, 10 % годовых = 100 + 400
        amount, start = selectors.suggested_interest(Loan.objects.get(pk=loan.pk), START + dt.timedelta(days=30))
    assert (amount, start) == (D("500.00"), START)


def test_fixed_and_interest_free(env):
    free = make_loan(env, interest_method="NONE", interest_rate=None, lender="ИП Тестовый", lender_kind="INDIVIDUAL")
    fixed = make_loan(env, interest_method="FIXED", fixed_interest=D("250.00"), interest_rate=None)
    with as_user(env.ceo):
        for loan in (free, fixed):
            services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.office.pk,
                                         "received_on": START}, key())
        with pytest.raises(DomainError) as exc:
            services.accrue_interest(free.pk, {"accrue_to": TODAY}, key())
        assert exc.value.code == "interest_free"
        _, op, _ = services.accrue_interest(fixed.pk, {"accrue_to": START + dt.timedelta(days=30)}, key())
        assert op.amount == D("250.00")
        _, op, _ = services.accrue_interest(fixed.pk, {"accrue_to": TODAY, "amount": D("260.00")}, key())
        assert op.amount == D("260.00")  # сумма по выписке кредитора, заданная директором
    assert saldo(env, "2041", fixed) == D("510.00")


def test_foreign_currency_loan_keeps_cost_and_realizes_fx(env):
    loan = make_loan(env, principal=D("1000.00"), currency="USD", interest_method="NONE", interest_rate=None)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.bank.pk}, key())
        assert exc.value.code == "currency_mismatch"
        services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.home_usd.pk,
                                     "received_on": START, "fx_rate": "10.00000000"}, key())
        loan, _, _ = services.repay(loan.pk, {"principal_amount": D("400.00"),
                                              "money_account_id": env.acc.home_usd.pk}, key())
    assert (loan.outstanding_principal, loan.principal_base) == (D("600.00"), D("6000.00"))
    assert saldo(env, "2040", loan) == D("6000.00")
    with as_user(env.ceo):
        loan, _, _ = services.repay(loan.pk, {"principal_amount": D("600.00"),
                                              "money_account_id": env.acc.home_usd.pk}, key())
    assert (loan.outstanding_principal, loan.principal_base, saldo(env, "2040", loan)) == (
        D("0.00"), D("0.00"), D("0.00"))


def test_schedule_and_overdue(env):
    loan = make_loan(env, interest_method="FIXED", fixed_interest=D("100.00"), interest_rate=None,
                     principal=D("3000.00"))
    lines = [{"due_date": START + dt.timedelta(days=30 * n), "principal": D("1000.00"), "interest": D("100.00")}
             for n in (1, 2, 5)]
    with as_user(env.ceo):
        with pytest.raises(DomainError):
            services.set_schedule(loan.pk, [{**lines[0], "principal": D("3000.01")}])
        services.set_schedule(loan.pk, lines)
        services.draw_down(loan.pk, {"amount": D("3000.00"), "money_account_id": env.acc.office.pk,
                                     "received_on": START}, key())
        services.accrue_interest(loan.pk, {"accrue_to": START + dt.timedelta(days=30)}, key())
        loan, _, _ = services.repay(loan.pk, {"principal_amount": D("1500.00"), "interest_amount": D("100.00"),
                                              "money_account_id": env.acc.office.pk}, key())
        state = selectors.schedule_state(Loan.objects.get(pk=loan.pk))
        late = selectors.overdue(Loan.objects.get(pk=loan.pk))
    assert [(r["principal_paid"], r["interest_paid"], r["overdue"]) for r in state] == [
        (D("1000.00"), D("100.00"), False), (D("500.00"), D("0.00"), True), (D("0.00"), D("0.00"), False)]
    assert late == {"principal": D("500.00"), "interest": D("100.00"), "since": START + dt.timedelta(days=60)}
    # срок договора прошёл — просрочен весь остаток
    old = make_loan(env, issued_at=START, due_date=TODAY - dt.timedelta(days=1), interest_method="NONE",
                    interest_rate=None, principal=D("500.00"))
    with as_user(env.ceo):
        services.draw_down(old.pk, {"amount": D("500.00"), "money_account_id": env.acc.office.pk,
                                    "received_on": START}, key())
        late = selectors.overdue(Loan.objects.get(pk=old.pk))
    assert late == {"principal": D("500.00"), "interest": D("0.00"), "since": TODAY - dt.timedelta(days=1)}


def test_module_exists_only_for_ceo(env):
    loan = make_loan(env)
    with as_user(env.ceo):
        services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.bank.pk,
                                     "received_on": START}, key())
    urls = [("get", "/api/v1/loans"), ("post", "/api/v1/loans"), ("get", f"/api/v1/loans/{loan.pk}"),
            ("get", f"/api/v1/loans/{loan.pk}/schedule"), ("put", f"/api/v1/loans/{loan.pk}/schedule"),
            ("get", f"/api/v1/loans/{loan.pk}/interest-preview?accrue_to={TODAY}"),
            ("post", f"/api/v1/loans/{loan.pk}/drawdowns"), ("post", f"/api/v1/loans/{loan.pk}/interest-accruals"),
            ("post", f"/api/v1/loans/{loan.pk}/repayments")]
    missing = uuid.uuid4()
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        client = client_for(user)
        for method, url in urls:
            kwargs = {} if method == "get" else {"format": "json", **idem()}
            got = getattr(client, method)(url, **({} if method == "get" else {"data": {}}), **kwargs)
            ghost = getattr(client, method)(url.replace(str(loan.pk), str(missing)),
                                            **({} if method == "get" else {"data": {}}), **kwargs)
            assert got.status_code == 404 and got.content == ghost.content, (user.role, method, url)
        with as_user(user):
            assert not selectors.visible_loans().exists()
            for call in (lambda: services.create_loan({}, key()), lambda: services.draw_down(loan.pk, {}, key()),
                         lambda: services.accrue_interest(loan.pk, {}, key()),
                         lambda: services.repay(loan.pk, {}, key()), lambda: services.set_schedule(loan.pk, [])):
                with pytest.raises(DomainError) as exc:
                    call()
                assert exc.value.status_code == 404
    assert Loan.unscoped.get(pk=loan.pk).drawn_total == D("1000.00")


def test_api_ceo_flow(env):
    ceo = client_for(env.ceo)
    r = ceo.post("/api/v1/loans", {"lender": "ООО «Тест-Кредитор»", "lender_kind": "COMPANY",
                                   "principal": "36500.00", "interest_method": "SIMPLE", "interest_rate": "10",
                                   "issued_at": str(START), "due_date": str(TODAY + dt.timedelta(days=30))},
                 format="json", **idem())
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    r = ceo.post(f"/api/v1/loans/{pk}/drawdowns", {"amount": "36500.00", "money_account_id": str(env.acc.bank.pk),
                                                   "received_on": str(START)}, format="json", **idem())
    assert r.status_code == 201 and r.json()["loan"]["outstanding_principal"] == "36500.00"
    to = START + dt.timedelta(days=30)
    assert ceo.get(f"/api/v1/loans/{pk}/interest-preview?accrue_to={to}").json()["amount"] == "300.00"
    r = ceo.post(f"/api/v1/loans/{pk}/interest-accruals", {"accrue_to": str(to)}, format="json", **idem())
    assert r.status_code == 201 and r.json()["operations"][0]["amount"] == "300.00"
    r = ceo.put(f"/api/v1/loans/{pk}/schedule", {"lines": [{"due_date": str(to), "principal": "500.00",
                                                           "interest": "300.00"}]}, format="json", **idem())
    assert r.status_code == 200 and r.json()["results"][0]["overdue"] is True
    r = ceo.post(f"/api/v1/loans/{pk}/repayments", {"principal_amount": "500.00", "interest_amount": "300.00",
                                                    "money_account_id": str(env.acc.bank.pk)}, format="json",
                 **idem())
    assert r.status_code == 201 and len(r.json()["operations"]) == 2
    card = ceo.get(f"/api/v1/loans/{pk}").json()
    assert (card["outstanding_principal"], card["interest_due"], card["overdue_principal"]) == (
        "36000.00", "0.00", "0.00")
    assert len(card["operations"]) == 4 and card["schedule"][0]["overdue"] is False
    assert ceo.post(f"/api/v1/loans/{pk}/repayments", {"principal_amount": "1.00",
                                                       "money_account_id": str(env.acc.bank.pk)},
                    format="json").status_code in (400, 422)  # без Idempotency-Key команда не принимается


def test_loan_entries_not_reversible_separately(env):
    from apps.adjustments import services as adjustments

    loan = make_loan(env)
    with as_user(env.ceo):
        _, op, _ = services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.bank.pk,
                                                "received_on": START}, key())
        with pytest.raises(Exception) as exc:
            adjustments.request_adjustment(company_id=env.company.pk, actor_id=env.ceo.pk,
                                           target_type="journal_entry", target_id=op.entry_id, reason="x",
                                           idempotency_key=key())
    assert "не сторнируются" in str(exc.value)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_db_level_hidden_from_non_ceo_and_operations_immutable(env, other_company):
    loan = make_loan(env)
    with as_user(env.ceo):
        _, op, _ = services.draw_down(loan.pk, {"amount": D("1000.00"), "money_account_id": env.acc.bank.pk,
                                                "received_on": START}, key())
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        with rls_context(env.company.pk, env.users[role].pk, role):
            assert Loan.unscoped.count() == 0 and LoanOperation.unscoped.count() == 0
    with rls_context(other_company.pk, role="CEO"):
        assert Loan.unscoped.count() == 0
    with rls_context(env.company.pk, env.ceo.pk, "CEO"):
        assert Loan.unscoped.count() == 1
        with pytest.raises(DatabaseError), transaction.atomic():
            LoanOperation.unscoped.filter(pk=op.pk).update(amount=D("1.00"))
        with pytest.raises(DatabaseError), transaction.atomic():
            LoanOperation.unscoped.filter(pk=op.pk).delete()
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_class WHERE relname IN ('loans_loan','loans_schedule_line',"
                    "'loans_operation') AND relrowsecurity AND relforcerowsecurity")
        assert cur.fetchone()[0] == 3

"""Личные взаиморасчёты директора (A3-09): проводки по матрице, конфиденциальность, идемпотентность.
Данные вымышленные."""
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.director import selectors, services
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import IdempotencyConflict
from apps.ledger.models import EntryLine, JournalEntry
from apps.requests.tests.conftest import D, as_user
from conftest import client_for


def key():
    return f"k-{uuid.uuid4()}"


def body(env, amount="1000.00", account=None, **extra):
    return {"money_account_id": (account or env.acc.office).pk, "amount": D(amount), "basis": "Тест"} | extra


def saldo(env, code):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, code).amount_base


def lines(entry):
    return {(ln.account_code, ln.side): ln.amount_base for ln in EntryLine.unscoped.filter(entry=entry)}


@pytest.mark.parametrize("kind,op,debit,credit", [
    ("contribution", "DIR_INVEST", "1020", "3010"),
    ("repayment_to_company", "DIR_SETTLE_IN", "1020", "2060"),
    ("personal_expense", "DIR_PERSONAL_EXPENSE", "2060", "1020"),
])
def test_postings_follow_matrix_and_are_confidential(env, kind, op, debit, credit):
    with as_user(env.ceo):
        entry = services.register(kind, body(env), key())
    assert entry.operation_type == op and entry.is_confidential
    got = lines(entry)
    assert got == {(debit, "DEBIT"): D("1000.00"), (credit, "CREDIT"): D("1000.00")}
    assert all(ln.is_confidential for ln in EntryLine.unscoped.filter(entry=entry))


def test_contribution_return_limited_by_3010(env):
    with as_user(env.ceo):
        services.register("contribution", body(env, "500.00"), key())
        with pytest.raises(DomainError) as exc:
            services.register("contribution_return", body(env, "500.01"), key())
        assert exc.value.code == "exceeds_contributions"
        entry = services.register("contribution_return", body(env, "500.00"), key())
    assert lines(entry) == {("3010", "DEBIT"): D("500.00"), ("1020", "CREDIT"): D("500.00")}
    assert saldo(env, "3010") == D("0.00")


def test_idempotent_replay_and_conflict(env):
    k = key()
    with as_user(env.ceo):
        first = services.register("personal_expense", body(env, "300.00"), k)
        again = services.register("personal_expense", body(env, "300.00"), k)
        assert again.pk == first.pk
        with pytest.raises(IdempotencyConflict):
            services.register("personal_expense", body(env, "301.00"), k)
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_PERSONAL_EXPENSE").count() == 1
    assert saldo(env, "2060") == D("-300.00")  # директор должен компании 300


@pytest.mark.parametrize("bad", ["0", "-1.00", "1.001"])
def test_rejects_bad_amount(env, bad):
    with as_user(env.ceo), pytest.raises(DomainError):
        services.register("contribution", body(env) | {"amount": bad}, key())


def test_basis_required(env):
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        services.register("contribution", body(env, basis=" "), key())
    assert exc.value.code == "basis_required"


@pytest.mark.parametrize("role", ["accountant", "cashier", "engineer", "requester"])
def test_service_and_selectors_ceo_only(env, role):
    user = getattr(env, role)
    with as_user(user):
        for call in (lambda: services.register("contribution", body(env), key()), selectors.summary,
                     selectors.operations):
            with pytest.raises(DomainError) as exc:
                call()
            assert exc.value.status_code == 404


def test_entries_hidden_from_staff_journal(env):
    with as_user(env.ceo):
        entry = services.register("personal_expense", body(env, "250.00"), key())
    for user in (env.accountant, env.cashier):
        with as_user(user):
            assert not ledger_selectors.journal(env.company.pk).filter(pk=entry.pk).exists()


def test_summary_and_operations(env):
    with as_user(env.ceo):
        services.register("contribution", body(env, "2000.00"), key())
        services.register("personal_expense", body(env, "700.00"), key())
        services.register("repayment_to_company", body(env, "200.00"), key())
        s = selectors.summary()
        ops = set(selectors.operations().values_list("operation_type", flat=True))
    assert s["contributions_3010"] == D("2000.00") and s["settlements_2060"] == D("-500.00")
    assert ops == {"DIR_INVEST", "DIR_PERSONAL_EXPENSE", "DIR_SETTLE_IN"}


def test_api_ceo_flow_and_404_for_others(env):
    ceo = client_for(env.ceo)
    hdr = {"HTTP_IDEMPOTENCY_KEY": key()}
    data = {"money_account_id": str(env.acc.office.pk), "amount": "150.00", "basis": "Вложение"}
    r = ceo.post("/api/v1/director/contributions", data, content_type="application/json", **hdr)
    assert r.status_code == 201, r.content
    r2 = ceo.post("/api/v1/director/contributions", data, content_type="application/json", **hdr)
    assert r2.status_code == 201 and r2.json()["id"] == r.json()["id"]
    assert ceo.get("/api/v1/director/summary").json()["contributions_3010"] == "150.00"
    assert len(ceo.get("/api/v1/director/operations").json()["results"]) == 1
    assert ceo.post("/api/v1/director/contributions", data, content_type="application/json").status_code == 400
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        c = client_for(user)
        assert c.get("/api/v1/director/summary").status_code == 404
        assert c.get("/api/v1/director/operations").status_code == 404
        r = c.post("/api/v1/director/personal-expenses", data, content_type="application/json",
                   HTTP_IDEMPOTENCY_KEY=key())
        assert r.status_code == 404
    assert JournalEntry.unscoped.filter(company=env.company, source_type="director").count() == 1

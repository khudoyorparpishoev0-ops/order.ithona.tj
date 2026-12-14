"""DIR_SETTLE_OUT — компания вернула деньги директору: Дт 2060 / Кт деньги (ACCOUNTING_RULES §11).
Не больше задолженности компании перед директором (кредитовое сальдо 2060); только CEO; конфиденциально; идемпотентно.
Расход не признаётся: строк 5xxx/6xxx нет. Данные вымышленные."""
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.director import services
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import IdempotencyConflict
from apps.ledger.models import EntryLine, JournalEntry
from apps.requests.tests.conftest import D, as_user
from conftest import client_for


def key():
    return f"k-{uuid.uuid4()}"


def owe_director(env, amount):
    """Компания становится должна директору: он оплатил поставщику лично (Дт 1210 / Кт 2060)."""
    with as_user(env.ceo):
        services.pay_for_company({"amount": D(amount), "supplier_id": env.supplier.pk, "basis": "Чек"}, key())


def saldo_2060(env):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, "2060").amount_base


def settle(env, amount, k=None, account=None):
    return services.register("settlement_to_director",
                             {"money_account_id": (account or env.acc.office).pk, "amount": D(amount),
                              "basis": "Возврат директору"}, k or key())


def test_partial_and_full_settlement_post_2060_against_money(env):
    owe_director(env, "500.00")
    debt = saldo_2060(env)
    with as_user(env.ceo):
        e = settle(env, "200.00")
        lines = {(ln.account_code, ln.side): ln.amount_base for ln in EntryLine.unscoped.filter(entry=e)}
        assert lines == {("2060", "DEBIT"): D("200.00"), ("1020", "CREDIT"): D("200.00")}
        assert e.operation_type == "DIR_SETTLE_OUT" and e.is_confidential
        assert all(ln.is_confidential for ln in EntryLine.unscoped.filter(entry=e))
        assert not EntryLine.unscoped.filter(entry=e, account_code__regex=r"^[56]").exists()  # не расход
        settle(env, "300.00")
    assert abs(saldo_2060(env)) == abs(debt) - D("500.00")


def test_settlement_beyond_debt_is_rejected_and_rolled_back(env):
    owe_director(env, "100.00")
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        settle(env, "100.01")
    assert exc.value.code == "exceeds_company_debt_to_director"
    assert not JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SETTLE_OUT").exists()


def test_settlement_without_debt_is_rejected(env):
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        settle(env, "1.00")
    assert exc.value.code == "exceeds_company_debt_to_director"


def test_settlement_is_idempotent(env):
    owe_director(env, "300.00")
    k = key()
    with as_user(env.ceo):
        a = settle(env, "100.00", k)
        b = settle(env, "100.00", k)
        assert a.pk == b.pk
        with pytest.raises(IdempotencyConflict):
            settle(env, "150.00", k)
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SETTLE_OUT").count() == 1


def test_api_ceo_only_and_hidden_for_others(env):
    owe_director(env, "100.00")
    body = {"money_account_id": str(env.acc.office.pk), "amount": "40.00", "basis": "Возврат"}
    for user in (env.accountant, env.cashier):
        r = client_for(user).post("/api/v1/director/settlements-to-director", body, content_type="application/json",
                                  HTTP_IDEMPOTENCY_KEY=key())
        assert r.status_code == 404, (user, r.status_code)
    r = client_for(env.ceo).post("/api/v1/director/settlements-to-director", body, content_type="application/json",
                                 HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 201, r.content
    r = client_for(env.ceo).post("/api/v1/director/settlements-to-director", body | {"amount": "60.01"},
                                 content_type="application/json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 422 and "exceeds_company_debt_to_director" in r.content.decode()
    # не-CEO не видит проводку ни в операциях директора, ни в журнале и её карточке (прямая ссылка)
    entry = JournalEntry.unscoped.get(company=env.company, operation_type="DIR_SETTLE_OUT")
    for user in (env.accountant, env.cashier):
        c = client_for(user)
        j = c.get("/api/v1/journal-entries")
        assert j.status_code in (200, 403, 404) and str(entry.pk) not in j.content.decode()
        assert c.get(f"/api/v1/journal-entries/{entry.pk}").status_code in (403, 404)
    ops = client_for(env.ceo).get("/api/v1/director/operations").json()
    assert "DIR_SETTLE_OUT" in str(ops)
    assert client_for(env.accountant).get("/api/v1/director/operations").status_code == 404


def test_settlement_writes_audit_event(env):
    from apps.audit.models import AuditEvent
    owe_director(env, "50.00")
    with as_user(env.ceo):
        e = settle(env, "50.00")
    assert AuditEvent.objects.filter(company=env.company, action="director.settlement_to_director",
                                      object_id=str(e.pk)).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_parallel_settlements_cannot_exceed_debt(env):
    from apps.treasury.tests.test_concurrency import run_parallel
    owe_director(env, "1000.00")

    def run(account):
        def go():
            with rls_context(env.company.pk, env.ceo.pk, "CEO"):
                return settle(env, "700.00", account=account)
        return go

    results = run_parallel([run(env.acc.office), run(env.acc.office)])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and failed[0].code == "exceeds_company_debt_to_director", results
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SETTLE_OUT").count() == 1


def test_replay_after_debt_changed_returns_same_entry(env):
    """D-53: settle 100 (ключ k) → личный расход 30 → повтор settle 100 (ключ k) — та же проводка, без 422."""
    owe_director(env, "100.00")
    k = key()
    with as_user(env.ceo):
        first = settle(env, "100.00", k)
        services.register("personal_expense", {"money_account_id": env.acc.office.pk, "amount": D("30.00"),
                                               "basis": "Личное"}, key())
        again = settle(env, "100.00", k)
    assert again.pk == first.pk
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SETTLE_OUT").count() == 1
    with as_user(env.ceo), pytest.raises(IdempotencyConflict):
        settle(env, "99.00", k)  # другое тело с тем же ключом по-прежнему конфликт


def test_settlement_limited_in_account_currency(env):
    """Долг компании перед директором только в TJS: возврат с USD-счёта отклоняется, хотя в TJS-эквиваленте
    сумма меньше долга (сальдо 2060 в USD ушло бы в минус)."""
    from apps.treasury import fx
    from apps.treasury.tests.conftest import fund
    from conftest import TEST_TODAY

    owe_director(env, "5000.00")
    with as_user(env.ceo):
        fx.record_rate(company_id=env.company.pk, actor_id=env.ceo.pk, currency="USD", rate=D("10.00"),
                       rate_date=TEST_TODAY)
    fund(env.ceo, env.acc.office_usd, "100.00", fx_rate=D("10.00"))
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        settle(env, "10.00", account=env.acc.office_usd)
    assert exc.value.code == "exceeds_company_debt_to_director"
    assert not JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SETTLE_OUT").exists()

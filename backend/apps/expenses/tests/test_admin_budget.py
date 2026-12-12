"""A3-05b: административный бюджет (план/факт) и реестр долгосрочных активов 1500. Данные вымышленные."""
import pytest
from django.db import connection

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.expenses import selectors, services
from apps.expenses.models import AdminBudget
from apps.ledger.models import JournalEntry
from apps.requests.tests.conftest import TODAY, D, add_doc, approved_request, as_user, key, pay, verify
from conftest import client_for

pytestmark = pytest.mark.django_db
YEAR = TODAY.year


def lines(env, *rows):
    return [{"category_id": env.cat[code].pk, "month": m, "amount": D(a)} for code, m, a in rows]


def approved_budget(env, *rows):
    with as_user(env.ceo):
        b, _ = services.create_admin_budget(YEAR, lines(env, *rows), key())
        return services.approve_admin_budget(b.pk)


def recognized_admin(env, code, amount):
    req = approved_request(env, amount=amount, category=code, project=False)
    pay(env, env.cashier, req, amount)
    alloc = add_doc(env, env.accountant, req, amount, doc_type="CASH_RECEIPT")
    verify(env, env.ceo, req, alloc)
    return req


def test_budget_versions_and_approval_create_no_postings(env):
    before = JournalEntry.unscoped.count()
    b1 = approved_budget(env, ("RENT", TODAY.month, "5000.00"), ("INTERNET", TODAY.month, "300.00"))
    assert b1.status == "APPROVED" and b1.version == 1
    with as_user(env.ceo):
        b2, _ = services.create_admin_budget(YEAR, lines(env, ("RENT", TODAY.month, "6000.00")), key())
        with pytest.raises(DomainError) as exc:
            services.create_admin_budget(YEAR, lines(env, ("RENT", 1, "1.00")), key())
        assert exc.value.code == "draft_exists"
        services.approve_admin_budget(b2.pk)
        assert services.approve_admin_budget(b2.pk).pk == b2.pk  # повтор
        with pytest.raises(DomainError) as exc:
            services.update_admin_budget(b2.pk, lines(env, ("RENT", 1, "1.00")))
        assert exc.value.code == "budget_not_draft"
    assert AdminBudget.unscoped.get(pk=b1.pk).status == "SUPERSEDED"
    assert AdminBudget.unscoped.filter(year=YEAR, status="APPROVED").count() == 1
    assert JournalEntry.unscoped.count() == before


@pytest.mark.parametrize("bad, code", [
    (("MATERIALS", 1, "10.00"), "invalid_category"),  # статья проекта — не административная
    (("RENT", 13, "10.00"), "invalid_month"),
    (("RENT", 1, "-1.00"), "invalid_amount"),
    (("RENT", 1, "1.001"), "invalid_amount"),
])
def test_invalid_lines_rejected(env, bad, code):
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.create_admin_budget(YEAR, lines(env, bad), key())
    assert exc.value.code == code


def test_duplicate_line_and_idempotency(env):
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.create_admin_budget(YEAR, lines(env, ("RENT", 1, "1.00"), ("RENT", 1, "2.00")), key())
        assert exc.value.code == "duplicate_line"
        k = key()
        a, created = services.create_admin_budget(YEAR, lines(env, ("RENT", 1, "1.00")), k)
        b, created2 = services.create_admin_budget(YEAR, lines(env, ("RENT", 1, "1.00")), k)
    assert created and not created2 and a.pk == b.pk


def test_plan_fact_uses_recognized_expense_only(env):
    approved_budget(env, ("STATIONERY", TODAY.month, "1000.00"))
    # Оплата без документа — не факт (канон §9.2)
    req = approved_request(env, amount="400.00", category="STATIONERY", project=False)
    pay(env, env.cashier, req, "400.00")
    with as_user(env.ceo):
        data = selectors.admin_plan_fact(env.company.pk, YEAR)
    row = next(c for c in data["categories"] if c["code"] == "STATIONERY")
    assert row["plan"] == D("1000.00") and row["fact"] == D("0.00")
    alloc = add_doc(env, env.accountant, req, "400.00", doc_type="CASH_RECEIPT")
    verify(env, env.ceo, req, alloc)
    recognized_admin(env, "STATIONERY", "250.00")
    with as_user(env.ceo):
        data = selectors.admin_plan_fact(env.company.pk, YEAR)
    row = next(c for c in data["categories"] if c["code"] == "STATIONERY")
    month = row["months"][TODAY.month - 1]
    assert (month["plan"], month["fact"]) == (D("1000.00"), D("650.00"))
    assert row["deviation"] == D("-350.00") and data["fact_total"] == D("650.00")


def test_section_exists_only_for_ceo(env):
    b = approved_budget(env, ("RENT", 1, "5000.00"))
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        c = client_for(user)
        for path in (f"/api/v1/admin-budget?year={YEAR}", "/api/v1/admin-budget/versions",
                     f"/api/v1/admin-budget/versions/{b.pk}", "/api/v1/fixed-assets"):
            assert c.get(path).status_code == 404, (user.role, path)
        assert c.post(f"/api/v1/admin-budget/versions/{b.pk}/approve",
                      HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
        with as_user(user):
            with pytest.raises(DomainError):
                services.create_admin_budget(YEAR, lines(env, ("RENT", 2, "1.00")), key())


def test_api_flow_needs_step_up(env):
    body = {"year": YEAR, "lines": [{"category_id": str(env.cat["RENT"].pk), "month": 3, "amount": "700.00"}]}
    stale = client_for(env.ceo, fresh_mfa=False)
    assert stale.post("/api/v1/admin-budget/versions", body, format="json",
                      HTTP_IDEMPOTENCY_KEY=key()).status_code == 403
    ceo = client_for(env.ceo)
    r = ceo.post("/api/v1/admin-budget/versions", body, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 201, r.content
    bid = r.json()["id"]
    r = ceo.post(f"/api/v1/admin-budget/versions/{bid}/approve", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    r = ceo.get(f"/api/v1/admin-budget?year={YEAR}")
    rent = next(c for c in r.json()["categories"] if c["code"] == "RENT")
    assert rent["plan"] == "700.00" and rent["months"][2]["plan"] == "700.00"
    assert ceo.get("/api/v1/admin-budget?year=1999").status_code == 400


def test_fixed_assets_register_from_ledger(env):
    req = approved_request(env, amount="12000.00", category="CAPITAL_ASSET", project=False)
    pay(env, env.cashier, req, "12000.00")
    alloc = add_doc(env, env.accountant, req, "12000.00")
    verify(env, env.ceo, req, alloc)
    with as_user(env.ceo):
        rows = selectors.fixed_assets(env.company.pk)
    assert len(rows) == 1 and rows[0]["cost"] == D("12000.00") and rows[0]["payment_request_id"] == req.pk
    r = client_for(env.ceo).get("/api/v1/fixed-assets").json()
    assert r["total_cost"] == "12000.00" and r["results"][0]["payment_request_id"] == str(req.pk)


def test_admin_budget_rows_hidden_from_non_ceo_in_db(env):
    approved_budget(env, ("RENT", 1, "5000.00"))
    with rls_context(env.company.pk, env.accountant.pk, "ACCOUNTANT"):
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM expenses_admin_budget")
            budgets = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM expenses_admin_budget_line")
            rows = cur.fetchone()[0]
    from conftest import STRICT_APP_ROLE
    if STRICT_APP_ROLE:
        assert (budgets, rows) == (0, 0)

"""D-39: карточка проекта — бюджет, расходы и резервы по статьям (канон §9.5, FINANCIAL_MODEL п. 7.3).
Числа сверяются с проверкой лимита при утверждении, с заявками и с книгой. Данные вымышленные."""
import pytest

from apps.adjustments.testing import approved_adjustment
from apps.ledger import selectors as ledger_selectors
from apps.projects import services as project_services
from apps.requests import selectors, services
from apps.requests.models import PaymentRequest
from apps.treasury.models import Reservation
from conftest import client_for

from .conftest import D, add_doc, approved_request, as_user, key, pay, verify

pytestmark = pytest.mark.django_db
URL = "/api/v1/projects/{}/finance"


def finance(env, user=None):
    resp = client_for(user or env.ceo).get(URL.format(env.project.pk))
    assert resp.status_code == 200, resp.content
    return resp.json()


def item(data, name):
    return next(r for r in data["items"] if r["budget_item"] == name)


def reserve(req):
    row = Reservation.unscoped.filter(payment_request_id=req.pk, status="ACTIVE").first()
    return row.amount if row else D("0.00")


def limit_check(env, name):
    with as_user(env.ceo):
        return project_services.check_budget(env.project.pk, name, 0)


def assert_matches_limit_check(env, data):
    """Одни и те же числа: занятость и остаток в карточке = проверке лимита при утверждении заявки."""
    for row in data["items"]:
        check = limit_check(env, row["budget_item"])
        assert D(row["occupied"]) == check.occupied and D(row["limit"]) == check.limit
        assert D(row["available"]) == check.available and row["state"] == check.state
        breakdown = sum((D(v) for v in row["breakdown"].values()), D("0"))
        assert breakdown == D(row["occupied"])          # раскладка п. 7.3 в сумме даёт занятость


def book_1210_2010(env):
    with as_user(env.ceo):
        prepaid = ledger_selectors.account_balance(env.company.pk, "1210").amount_base
        payable = ledger_selectors.account_balance(env.company.pk, "2010").amount_base
    return prepaid, abs(payable)


def test_empty_budget_shows_limits_and_zero_usage(env):
    data = finance(env)
    assert data["currency"] == "TJS" and data["warn_threshold_pct"] == 80
    mat = item(data, "MATERIALS")
    assert (mat["limit"], mat["occupied"], mat["available"], mat["reserved"], mat["state"]) == (
        "50000.00", "0.00", "50000.00", "0.00", "OK")
    assert data["totals"]["limit"] == "80000.00"
    assert_matches_limit_check(env, data)


def test_approved_request_occupies_budget_and_is_reserved(env):
    req = approved_request(env, amount="30000.00")
    mat = item(finance(env), "MATERIALS")
    assert (mat["approved"], mat["occupied"], mat["reserved"], mat["paid"]) == (
        "30000.00", "30000.00", "30000.00", "0.00")
    assert mat["breakdown"]["approved_not_executed"] == "30000.00"
    assert D(mat["reserved"]) == reserve(req)
    assert_matches_limit_check(env, finance(env))


def test_partial_payment_document_and_verification(env):
    req = approved_request(env, amount="30000.00")
    pay(env, env.cashier, req, "12000.00")
    data = finance(env)
    mat = item(data, "MATERIALS")
    assert (mat["paid"], mat["reserved"], mat["paid_without_verified_documents"], mat["occupied"]) == (
        "12000.00", "18000.00", "12000.00", "30000.00")
    alloc = add_doc(env, env.accountant, req, "10000.00")
    mat = item(finance(env), "MATERIALS")
    assert (mat["documents_pending_verification"], mat["expense_recognized"]) == ("10000.00", "0.00")
    verify(env, env.accountant, req, alloc)
    data = finance(env)
    mat = item(data, "MATERIALS")
    assert (mat["documents_pending_verification"], mat["expense_recognized"],
            mat["paid_without_verified_documents"], mat["recognized_unpaid"]) == (
        "0.00", "10000.00", "2000.00", "0.00")
    prepaid, payable = book_1210_2010(env)              # сверка с книгой
    assert D(data["totals"]["paid_without_verified_documents"]) == prepaid
    assert D(data["totals"]["recognized_unpaid"]) == payable
    assert_matches_limit_check(env, data)


def test_recognized_before_payment_is_payable(env):
    req = approved_request(env, amount="20000.00")
    verify(env, env.accountant, req, add_doc(env, env.accountant, req, "8000.00"))
    data = finance(env)
    mat = item(data, "MATERIALS")
    assert (mat["expense_recognized"], mat["recognized_unpaid"], mat["paid"]) == ("8000.00", "8000.00", "0.00")
    assert D(data["totals"]["recognized_unpaid"]) == book_1210_2010(env)[1]
    assert_matches_limit_check(env, data)


def test_supplier_refund_reduces_paid_and_restores_reserve(env):
    req = approved_request(env, amount="30000.00")
    pay(env, env.cashier, req, "20000.00")
    with as_user(env.cashier):
        services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("5000.00"), idempotency_key=key())
    mat = item(finance(env), "MATERIALS")
    assert (mat["paid"], mat["reserved"], mat["occupied"]) == ("15000.00", "15000.00", "30000.00")
    assert D(mat["reserved"]) == reserve(req)
    assert_matches_limit_check(env, finance(env))


def test_payment_storno_restores_figures(env):
    req = approved_request(env, amount="30000.00")
    wrong, _, _ = pay(env, env.cashier, req, "12000.00")
    with as_user(env.ceo):
        adj = approved_adjustment(env.company, env.ceo, target_id=wrong.entry_id)
        services.reverse_operation(req.pk, kind="PAYMENT", operation_id=wrong.pk, adjustment_id=adj,
                                   reason="Ошибочная оплата")
    mat = item(finance(env), "MATERIALS")
    assert (mat["paid"], mat["reserved"], mat["paid_without_verified_documents"]) == ("0.00", "30000.00", "0.00")
    assert_matches_limit_check(env, finance(env))


def test_cancelled_request_frees_budget_and_reserve(env):
    req = approved_request(env, amount="30000.00")
    with as_user(env.ceo):
        services.cancel(req.pk, reason="Не нужна")
    data = finance(env)
    mat = item(data, "MATERIALS")
    assert (mat["approved"], mat["occupied"], mat["reserved"]) == ("0.00", "0.00", "0.00")
    assert_matches_limit_check(env, data)


def test_totals_sum_items_and_overrun_state(env):
    approved_request(env, amount="30000.00")
    approved_request(env, amount="15000.00", category="EQUIPMENT", approve={"allow_unfunded": True})
    data = finance(env)
    assert D(data["totals"]["occupied"]) == sum((D(r["occupied"]) for r in data["items"]), D("0"))
    assert D(data["totals"]["reserved"]) == sum((D(r["reserved"]) for r in data["items"]), D("0"))
    assert item(data, "EQUIPMENT")["state"] == "OK"
    approved_request(env, amount="2000.00", category="EQUIPMENT", approve={"allow_unfunded": True})
    eq = item(finance(env), "EQUIPMENT")
    assert (eq["occupied"], eq["state"]) == ("17000.00", "WARN")  # порог 80 % от 20 000
    assert_matches_limit_check(env, finance(env))


def test_selector_occupancy_equals_budget_provider(env):
    req = approved_request(env, amount="30000.00")
    pay(env, env.cashier, req, "9000.00")
    rows = selectors.project_finance_by_item(env.company.pk, env.project.pk)
    assert rows["MATERIALS"]["occupancy"] == selectors.budget_occupancy(env.project.pk, "MATERIALS")


@pytest.mark.parametrize("role", ["ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"])
def test_other_roles_get_404_like_missing_project(env, role):
    approved_request(env, amount="30000.00")
    client = client_for(env.users[role])
    real = client.get(URL.format(env.project.pk))
    missing = client.get(URL.format("01900000-0000-7000-8000-000000000000"))
    assert real.status_code == missing.status_code == 404
    assert real.json() == missing.json()               # нет оракула существования
    assert "30000" not in real.content.decode()


def test_other_company_ceo_cannot_see_project(env, other_ceo):
    approved_request(env, amount="30000.00")
    resp = client_for(other_ceo).get(URL.format(env.project.pk))
    assert resp.status_code == 404 and "30000" not in resp.content.decode()


def test_service_refuses_non_ceo(env):
    with as_user(env.accountant):
        with pytest.raises(Exception) as exc:
            project_services.project_finance(env.project)
    assert exc.value.status_code == 404


def test_read_only_no_writes(env):
    req = approved_request(env, amount="30000.00")
    before = (PaymentRequest.unscoped.get(pk=req.pk).paid_total, Reservation.unscoped.count())
    finance(env)
    finance(env)
    assert (PaymentRequest.unscoped.get(pk=req.pk).paid_total, Reservation.unscoped.count()) == before

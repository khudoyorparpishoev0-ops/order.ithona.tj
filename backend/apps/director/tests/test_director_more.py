"""A3-09 (продолжение): займы собственника, зарплата директора, оплата директором расходов компании.
Проводки — по матрице ACCOUNTING_RULES §11/§8; только CEO; конфиденциально; идемпотентно. Данные вымышленные."""
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.director import selectors, services
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import IdempotencyConflict
from apps.ledger.models import EntryLine, JournalEntry
from apps.payroll.models import Employee
from apps.requests.tests.conftest import D, as_user
from conftest import client_for


def key():
    return f"k-{uuid.uuid4()}"


def body(env, amount="1000.00", account=None, **extra):
    return {"money_account_id": (account or env.acc.office).pk, "amount": D(amount), "basis": "Тест"} | extra


def lines(entry):
    return {(ln.account_code, ln.side): ln.amount_base for ln in EntryLine.unscoped.filter(entry=entry)}


def saldo(env, code, **an):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, code, **an).amount_base


@pytest.fixture
def director(env):
    return Employee.unscoped.create(company=env.company, full_name="Директор (тест)", department="OFFICE",
                                    pay_scheme="FIXED_MONTHLY", user=env.ceo, is_confidential=True,
                                    created_by=env.ceo, idempotency_key=key())


def test_owner_loan_receive_and_repay_limited_by_2050(env):
    with as_user(env.ceo):
        got = services.register("owner_loan", body(env, "800.00"), key())
        assert got.operation_type == "OWNER_LOAN_RECEIVE" and got.is_confidential
        assert lines(got) == {("1020", "DEBIT"): D("800.00"), ("2050", "CREDIT"): D("800.00")}
        with pytest.raises(DomainError) as exc:
            services.register("owner_loan_repayment", body(env, "800.01"), key())
        assert exc.value.code == "exceeds_owner_loans"
        back = services.register("owner_loan_repayment", body(env, "300.00"), key())
    assert lines(back) == {("2050", "DEBIT"): D("300.00"), ("1020", "CREDIT"): D("300.00")}
    assert saldo(env, "2050") == D("500.00")
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="OWNER_LOAN_REPAY").count() == 1


def test_salary_accrue_once_per_month_pay_and_offset(env, director):
    with as_user(env.ceo):
        acc = services.accrue_salary({"amount": D("5000.00"), "period": "2027-01-01", "basis": "Оклад"}, key())
        assert lines(acc) == {("6020", "DEBIT"): D("5000.00"), ("2030", "CREDIT"): D("5000.00")}
        assert acc.is_confidential
        assert {ln.employee_id for ln in EntryLine.unscoped.filter(entry=acc)} == {director.pk}
        again = services.accrue_salary({"amount": D("5000.00"), "period": "2027-01-01", "basis": "Оклад"}, key())
        assert again.pk == acc.pk  # повторное начисление за тот же месяц — та же проводка
        with pytest.raises(IdempotencyConflict):
            services.accrue_salary({"amount": D("6000.00"), "period": "2027-01-01", "basis": "Оклад"}, key())
        pay = services.pay_salary(body(env, "3000.00"), key())
        assert lines(pay) == {("2030", "DEBIT"): D("3000.00"), ("1020", "CREDIT"): D("3000.00")}
        off = services.offset_salary({"amount": D("1500.00"), "basis": "Зачёт"}, key())
        assert lines(off) == {("2030", "DEBIT"): D("1500.00"), ("2060", "CREDIT"): D("1500.00")}
        with pytest.raises(DomainError) as exc:
            services.pay_salary(body(env, "500.01"), key())
        assert exc.value.code == "exceeds_salary_due"
        with pytest.raises(DomainError) as exc:
            services.offset_salary({"amount": D("500.01"), "basis": "Зачёт"}, key())
        assert exc.value.code == "exceeds_salary_due"
        assert selectors.summary()["salary_due_2030"] == D("500.00")
    assert saldo(env, "2030", employee_id=director.pk) == D("500.00")
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SALARY_ACCRUE").count() == 1
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SALARY_PAY").count() == 1


def test_salary_needs_director_card_and_month_start(env):
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.accrue_salary({"amount": D("1.00"), "period": "2027-01-01", "basis": "x"}, key())
        assert exc.value.code == "director_employee_missing"
    assert not JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SALARY_ACCRUE").exists()


def test_salary_period_must_be_month_start(env, director):
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        services.accrue_salary({"amount": D("1.00"), "period": "2027-01-15", "basis": "x"}, key())
    assert exc.value.code == "invalid_period"


def test_pay_salary_without_accrual_rejected_and_rolled_back(env, director):
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        services.pay_salary(body(env, "10.00"), key())
    assert exc.value.code == "exceeds_salary_due"
    assert not JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SALARY_PAY").exists()


def test_paid_for_company_is_advance_to_supplier_against_2060(env):
    with as_user(env.ceo):
        e = services.pay_for_company({"amount": D("400.00"), "supplier_id": env.supplier.pk, "basis": "Чек"}, key())
        assert lines(e) == {("1210", "DEBIT"): D("400.00"), ("2060", "CREDIT"): D("400.00")}
        assert e.is_confidential
        assert {ln.counterparty_id for ln in EntryLine.unscoped.filter(entry=e, account_code="1210")} \
            == {env.supplier.pk}
        with pytest.raises(DomainError) as exc:
            services.pay_for_company({"amount": D("1.00"), "supplier_id": env.supplier.pk, "basis": "x",
                                      "payment_request_id": uuid.uuid4()}, key())
        assert exc.value.code == "not_supported"
        with pytest.raises(DomainError) as exc:
            services.pay_for_company({"amount": D("1.00"), "supplier_id": uuid.uuid4(), "basis": "x"}, key())
        assert exc.value.code == "supplier_not_found"
    # Расход не признан: ни 5010, ни 6010 проводка не трогает (канон §9.2).
    assert not EntryLine.unscoped.filter(entry=e, account_code__in=("5010", "6010")).exists()


@pytest.mark.parametrize("role", ["accountant", "cashier", "engineer", "requester"])
def test_new_services_ceo_only(env, director, role):
    user = getattr(env, role)
    calls = (
        lambda: services.register("owner_loan", body(env), key()),
        lambda: services.accrue_salary({"amount": D("1.00"), "period": "2027-01-01", "basis": "x"}, key()),
        lambda: services.pay_salary(body(env, "1.00"), key()),
        lambda: services.offset_salary({"amount": D("1.00"), "basis": "x"}, key()),
        lambda: services.pay_for_company({"amount": D("1.00"), "supplier_id": env.supplier.pk, "basis": "x"}, key()),
    )
    with as_user(user):
        for call in calls:
            with pytest.raises(DomainError) as exc:
                call()
            assert exc.value.status_code == 404
    assert not JournalEntry.unscoped.filter(company=env.company, source_type="director").exists()


def test_staff_do_not_see_director_salary_or_loans_in_journal_and_balances(env, director):
    with as_user(env.ceo):
        services.register("owner_loan", body(env, "900.00"), key())
        services.accrue_salary({"amount": D("700.00"), "period": "2027-02-01", "basis": "x"}, key())
        services.pay_for_company({"amount": D("50.00"), "supplier_id": env.supplier.pk, "basis": "x"}, key())
    ids = set(JournalEntry.unscoped.filter(company=env.company, source_type="director").values_list("pk", flat=True))
    assert len(ids) == 3
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        with as_user(user):
            assert not ledger_selectors.journal(env.company.pk).filter(pk__in=ids).exists()
            assert ledger_selectors.account_balance(env.company.pk, "2030").amount_base == D("0.00")
            assert ledger_selectors.account_balance(env.company.pk, "1210").amount_base == D("0.00")


ROUTES = [
    ("/api/v1/director/owner-loans", lambda env: {"money_account_id": str(env.acc.office.pk), "amount": "100.00",
                                                   "basis": "Заём"}),
    ("/api/v1/director/salary-accruals", lambda env: {"amount": "100.00", "period": "2027-03-01", "basis": "Оклад"}),
    ("/api/v1/director/company-expense-payments", lambda env: {"amount": "10.00", "supplier_id": str(env.supplier.pk),
                                                                "basis": "Чек"}),
]


@pytest.mark.parametrize("path,make", ROUTES)
def test_api_routes_ceo_201_idempotent_and_404_for_others(env, director, path, make):
    data = make(env)
    hdr = {"HTTP_IDEMPOTENCY_KEY": key()}
    ceo = client_for(env.ceo)
    r = ceo.post(path, data, content_type="application/json", **hdr)
    assert r.status_code == 201, r.content
    assert ceo.post(path, data, content_type="application/json", **hdr).json()["id"] == r.json()["id"]
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        assert client_for(user).post(path, data, content_type="application/json",
                                     HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    assert JournalEntry.unscoped.filter(company=env.company, source_type="director").count() == 1


def test_api_payout_offset_repayment_routes(env, director):
    ceo = client_for(env.ceo)

    def post(path, data):
        return ceo.post(path, data, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key())

    assert post("/api/v1/director/salary-accruals", {"amount": "1000.00", "period": "2027-04-01",
                                                      "basis": "Оклад"}).status_code == 201
    acc = str(env.acc.office.pk)
    assert post("/api/v1/director/salary-payouts", {"money_account_id": acc, "amount": "600.00",
                                                     "basis": "Выплата"}).status_code == 201
    assert post("/api/v1/director/salary-offsets", {"amount": "400.00", "basis": "Зачёт"}).status_code == 201
    r = post("/api/v1/director/salary-offsets", {"amount": "0.01", "basis": "Зачёт"})
    assert r.status_code == 422 and "exceeds_salary_due" in r.content.decode()
    assert post("/api/v1/director/owner-loans", {"money_account_id": acc, "amount": "50.00",
                                                  "basis": "Заём"}).status_code == 201
    r = post("/api/v1/director/owner-loan-repayments", {"money_account_id": acc, "amount": "50.01", "basis": "x"})
    assert r.status_code == 422 and "exceeds_owner_loans" in r.content.decode()
    assert ceo.get("/api/v1/director/summary").json()["salary_due_2030"] == "0.00"

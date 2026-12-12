# ruff: noqa: F811 — env импортируется как фикстура pytest и принимается параметром
"""AGENT-05: независимые атаки на решения №83 и №84 (двойное погашение долга, гонки, обходы ролей)."""

import threading
from decimal import Decimal as D

import pytest
from django.db import connections

from apps.accountable import services as accountable_services
from apps.core.api_errors import DomainError
from apps.ledger.models import EntryLine, JournalEntry
from apps.payroll import services
from apps.payroll.models import PayrollLine
from apps.payroll.tests.test_decisions_83_84 import accountable_setup, ask
from apps.payroll.tests.test_payroll import key
from apps.requests.tests.conftest import _documents_storage, as_user, env  # noqa: F401
from conftest import client_for


def _saldo_1100(env, account_id):  # noqa: F811
    rows = EntryLine.unscoped.filter(company=env.company, account__code="1100", money_account_id=account_id)
    return sum((r.amount_base if r.side == "DEBIT" else -r.amount_base for r in rows), D("0.00"))


def _limit(env, pct="100.00"):  # noqa: F811
    with as_user(env.ceo):
        services.set_withholding_limit(D(pct), "QA: тестовое значение, нормы РТ не проверялись")


@pytest.mark.django_db
def test_84_two_withholdings_cannot_repay_debt_twice(env):
    emp, req, row, sheet = accountable_setup(env, amount="2000.00")
    _limit(env)
    w1 = ask(env, sheet, emp, req, "1500.00")
    w2 = ask(env, sheet, emp, req, "1500.00")
    with as_user(env.ceo):
        services.approve_withholding(w1.pk, "QA")
        with pytest.raises(DomainError):
            services.approve_withholding(w2.pk, "QA")
    assert _saldo_1100(env, row.money_account_id) == D("500.00")
    assert PayrollLine.unscoped.get(pk=w1.line_id).withheld == D("1500.00")


@pytest.mark.django_db
def test_84_money_returned_after_request_cannot_be_withheld_again(env):
    emp, req, row, sheet = accountable_setup(env, amount="1000.00")
    _limit(env)
    w = ask(env, sheet, emp, req, "1000.00")
    with as_user(env.accountant):
        ret = accountable_services.return_funds(req.pk, amount=D("1000.00"), idempotency_key=key())
    with as_user(env.cashier):
        accountable_services.confirm_return(ret.pk, key())
    with as_user(env.ceo), pytest.raises(DomainError):
        services.approve_withholding(w.pk, "QA")
    assert _saldo_1100(env, row.money_account_id) == D("0.00")
    assert not JournalEntry.unscoped.filter(source_type="payroll_withholding").exists()


@pytest.mark.django_db
def test_84_only_ceo_decides_via_api_and_repeat_does_not_double(env):
    emp, req, row, sheet = accountable_setup(env, amount="1000.00")
    _limit(env)
    w = ask(env, sheet, emp, req, "300.00")
    for who in (env.accountant, env.cashier, env.engineer, env.requester):
        r = client_for(who).post(f"/api/v1/payroll-withholdings/{w.pk}/approve", {}, format="json",
                                 HTTP_IDEMPOTENCY_KEY=key())
        assert r.status_code in (403, 404), (who.role, r.status_code)
    ceo = client_for(env.ceo)
    a = ceo.post(f"/api/v1/payroll-withholdings/{w.pk}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    b = ceo.post(f"/api/v1/payroll-withholdings/{w.pk}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert a.status_code == 200 and b.status_code in (200, 409)
    assert JournalEntry.unscoped.filter(source_type="payroll_withholding").count() == 1
    assert _saldo_1100(env, row.money_account_id) == D("700.00")


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_84_parallel_approvals_of_competing_withholdings(env):
    emp, req, row, sheet = accountable_setup(env, amount="1000.00")
    _limit(env)
    ws = [ask(env, sheet, emp, req, "600.00") for _ in range(3)]
    barrier, out = threading.Barrier(3), []

    def go(w):
        try:
            c = client_for(env.ceo)
            barrier.wait(30)
            out.append(c.post(f"/api/v1/payroll-withholdings/{w.pk}/approve", {}, format="json",
                              HTTP_IDEMPOTENCY_KEY=key()).status_code)
        except Exception as exc:  # noqa: BLE001
            out.append(f"500 {exc}")
        finally:
            connections.close_all()

    ts = [threading.Thread(target=go, args=(w,)) for w in ws]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert out.count(200) == 1 and all(c in (200, 409, 422) for c in out), out
    assert _saldo_1100(env, row.money_account_id) == D("400.00")


@pytest.mark.django_db
def test_83_preliminary_sheet_cannot_be_paid_or_approved_via_api(env):
    import datetime as dt

    from apps.core.timeutils import business_today
    from apps.payroll.tests.test_payroll import employee

    period = business_today().replace(day=1)
    emp = employee(env, "QA Предварительный", rate="100.00", since=period - dt.timedelta(days=40))
    with as_user(env.engineer):
        ts, _ = services.create_timesheet({"period": period, "lines": [
            {"employee_id": emp.pk, "date": business_today(), "project_id": env.project.pk, "days": "1"}]}, key())
        services.submit_timesheet(ts.pk)
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": period, "scope": "PRODUCTION"}, key())
        services.submit_sheet(sheet.pk)
    ceo = client_for(env.ceo)
    r = ceo.post(f"/api/v1/payroll-sheets/{sheet.pk}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 409 and r.json()["error"]["code"] == "final_approval_blocked"
    r = client_for(env.cashier).post(f"/api/v1/payroll-sheets/{sheet.pk}/payouts", {
        "money_account_id": str(env.acc.office.pk), "lines": [{"employee_id": str(emp.pk), "amount": "10.00"}]},
        format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code in (404, 409, 422)
    assert not JournalEntry.unscoped.filter(source_id=sheet.pk).exists()

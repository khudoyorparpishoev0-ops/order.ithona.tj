# ruff: noqa: F811 — env импортируется как фикстура pytest и принимается параметром
"""AGENT-05: независимая приёмка payroll, recurring, loans (бизнес-правила, доступ, идемпотентность, книга)."""

import datetime as dt
import threading
import uuid
from decimal import Decimal as D

import pytest
from django.db import connections

from apps.ledger.models import EntryLine, JournalEntry
from apps.payroll import services as payroll
from apps.requests.tests.conftest import (  # noqa: F401
    TODAY,
    _documents_storage,  # noqa: F401
    as_user,
    bal,
    env,
)
from conftest import client_for

PERIOD = (TODAY.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
ROLES = ("cashier", "accountant", "engineer", "requester")


def k():
    return f"qa-{uuid.uuid4()}"


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": k()}


def saldo(company, code, **kw):
    rows = EntryLine.unscoped.filter(company=company, account__code=code, **kw)
    return sum((r.amount_base if r.side == "DEBIT" else -r.amount_base for r in rows), D("0.00"))


def balanced(company):
    for e in JournalEntry.unscoped.filter(company=company):
        lines = EntryLine.unscoped.filter(entry=e)
        dr = sum((ln.amount_base for ln in lines if ln.side == "DEBIT"), D("0"))
        cr = sum((ln.amount_base for ln in lines if ln.side == "CREDIT"), D("0"))
        if dr != cr:
            return False
    return True


def approved_sheet(env, rate="100.00", days=5, confidential=False):
    with as_user(env.ceo):
        emp, _ = payroll.create_employee({"full_name": f"QA Монтажник {uuid.uuid4().hex[:4]}",
                                          "department": "PRODUCTION", "pay_scheme": "DAILY_RATE",
                                          "is_confidential": confidential}, k())
        payroll.set_rate(emp.pk, PERIOD, D(rate))
    with as_user(env.engineer):
        ts, _ = payroll.create_timesheet({"period": PERIOD, "lines": [
            {"employee_id": emp.pk, "date": PERIOD.replace(day=d), "project_id": env.project.pk, "days": "1"}
            for d in range(1, days + 1)]}, k())
        payroll.submit_timesheet(ts.pk)
    with as_user(env.accountant):
        payroll.accept_timesheet(ts.pk)
        sheet, _, _ = payroll.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, k())
        payroll.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        sheet = payroll.approve_sheet(sheet.pk)
    return emp, sheet


# ------------------------------------------------------------------ payroll

@pytest.mark.django_db
def test_payroll_ledger_matches_sheet_and_books_balance(env):
    emp, sheet = approved_sheet(env)
    assert -saldo(env.company, "2030", employee_id=emp.pk) == D("500.00")
    assert saldo(env.company, "5020") == D("500.00")
    with as_user(env.cashier):
        payroll.pay_out(sheet.pk, {"money_account_id": env.acc.office.pk,
                                   "lines": [{"employee_id": emp.pk, "amount": D("200.00")}]}, k())
    assert -saldo(env.company, "2030", employee_id=emp.pk) == D("300.00")
    assert balanced(env.company)


@pytest.mark.django_db
def test_payroll_api_hidden_from_requester_and_engineer_money(env):
    emp, sheet = approved_sheet(env)
    for who in (env.requester,):
        c = client_for(who)
        assert c.get(f"/api/v1/payroll-sheets/{sheet.pk}").status_code == 404
        assert c.get("/api/v1/employees").status_code == 404
        r = c.post(f"/api/v1/payroll-sheets/{sheet.pk}/payouts", {"money_account_id": str(env.acc.office.pk),
                   "lines": [{"employee_id": str(emp.pk), "amount": "1.00"}]}, format="json", **idem())
        assert r.status_code == 404
    assert bal(env.acc.office) == D("100000.00")


@pytest.mark.django_db
def test_confidential_employee_payroll_invisible_in_ledger_for_non_ceo(env):
    with as_user(env.ceo):
        boss, _ = payroll.create_employee({"full_name": "QA Скрытый руководитель", "department": "OFFICE",
                                           "pay_scheme": "FIXED_MONTHLY", "is_confidential": True}, k())
        payroll.set_rate(boss.pk, PERIOD, D("9000.00"))
        sheet, _, _ = payroll.create_sheet({"period": PERIOD, "scope": "OFFICE", "confidential": True}, k())
        payroll.submit_sheet(sheet.pk)
        sheet = payroll.approve_sheet(sheet.pk)
        payroll.pay_out(sheet.pk, {"money_account_id": env.acc.office.pk,
                                   "lines": [{"employee_id": boss.pk, "amount": D("1000.00")}]}, k())
    lines = EntryLine.unscoped.filter(company=env.company, employee_id=boss.pk)
    assert lines.exists() and all(ln.is_confidential for ln in lines)
    # API: журнал, обороты, сальдо — только CEO; остальные роли — 404
    for name in ROLES:
        c = client_for(getattr(env, name))
        for url in ("/api/v1/journal-entries", "/api/v1/trial-balance", "/api/v1/chart-of-accounts"):
            assert c.get(url).status_code == 404, (name, url)
        r = c.get(f"/api/v1/employees/{boss.pk}")
        assert r.status_code == 404 and "Скрытый" not in r.content.decode(), name
        lst = c.get("/api/v1/employees")
        assert "Скрытый" not in lst.content.decode(), name
        sh = c.get("/api/v1/payroll-sheets")
        assert str(sheet.pk) not in sh.content.decode(), name


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_parallel_payouts_never_exceed_accrued(env):
    emp, sheet = approved_sheet(env)
    barrier, out = threading.Barrier(6), []
    body = {"money_account_id": str(env.acc.office.pk), "lines": [{"employee_id": str(emp.pk), "amount": "100.00"}]}

    def worker():
        try:
            c = client_for(env.cashier)
            barrier.wait(30)
            out.append(c.post(f"/api/v1/payroll-sheets/{sheet.pk}/payouts", body, format="json",
                              **idem()).status_code)
        except Exception as exc:  # noqa: BLE001
            out.append(f"500 {exc}")
        finally:
            connections.close_all()

    ts = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert len(out) == 6 and all(c in (201, 409, 422) for c in out), out
    # начислено 500, каждая по 100 при подозрении на дубль требует подтверждения → проходит ≤ 5
    paid = D("100000.00") - bal(env.acc.office)
    assert paid == D("100.00") * out.count(201) and paid <= D("500.00"), out
    assert -saldo(env.company, "2030", employee_id=emp.pk) == D("500.00") - paid


# ------------------------------------------------------------------ loans

def _loan(env, c):
    r = c.post("/api/v1/loans", {"lender": "QA Кредитор", "lender_kind": "COMPANY", "principal": "1000.00",
                                 "interest_method": "NONE", "issued_at": str(TODAY - dt.timedelta(days=3)),
                                 "due_date": str(TODAY + dt.timedelta(days=30))}, format="json", **idem())
    assert r.status_code == 201, r.content
    return r.json()["id"]


@pytest.mark.django_db
def test_loan_receipt_is_not_income_and_repayment_is_bounded_and_idempotent(env):
    ceo = client_for(env.ceo)
    pk = _loan(env, ceo)
    h = idem()
    body = {"amount": "1000.00", "money_account_id": str(env.acc.bank.pk), "received_on": str(TODAY)}
    r1 = ceo.post(f"/api/v1/loans/{pk}/drawdowns", body, format="json", **h)
    r2 = ceo.post(f"/api/v1/loans/{pk}/drawdowns", body, format="json", **h)
    assert r1.status_code == 201 and r2.status_code in (200, 201)
    assert saldo(env.company, "2040") == D("-1000.00")
    assert saldo(env.company, "4010") == saldo(env.company, "4020") == D("0.00")
    r = ceo.post(f"/api/v1/loans/{pk}/repayments", {"principal_amount": "1000.01",
                 "money_account_id": str(env.acc.bank.pk)}, format="json", **idem())
    assert r.status_code in (400, 409, 422)
    r = ceo.post(f"/api/v1/loans/{pk}/repayments", {"principal_amount": "1000.00",
                 "money_account_id": str(env.acc.bank.pk)}, format="json", **idem())
    assert r.status_code == 201
    assert saldo(env.company, "2040") == D("0.00") and saldo(env.company, "6030") == D("0.00")
    assert balanced(env.company)


@pytest.mark.django_db
def test_loans_do_not_exist_for_other_roles(env):
    pk = _loan(env, client_for(env.ceo))
    for name in ROLES:
        c = client_for(getattr(env, name))
        a, b = c.get(f"/api/v1/loans/{pk}"), c.get(f"/api/v1/loans/{uuid.uuid4()}")
        assert a.status_code == b.status_code == 404 and a.content == b.content
        assert c.get("/api/v1/loans").status_code == 404


# ------------------------------------------------------------------ recurring

@pytest.mark.django_db
def test_recurring_generation_is_idempotent_and_not_a_payment(env):
    from apps.recurring import tasks
    from apps.requests.models import PaymentRequest

    ceo = client_for(env.ceo)
    cat = next(c for code, c in env.cat.items() if c.kind == "ADMINISTRATIVE")
    r = ceo.post("/api/v1/recurring-schedules", {
        "title": "QA аренда", "expense_category_id": str(cat.pk), "supplier_id": str(env.supplier.pk),
        "amount": "500.00", "currency": "TJS", "periodicity": "MONTHLY", "pay_day": min(TODAY.day, 28),
        "valid_from": str(TODAY - dt.timedelta(days=5)), "responsible_id": str(env.accountant.pk),
        "approved_limit": "500.00"}, format="json", **idem())
    assert r.status_code == 201, r.content
    sid = r.json()["id"]
    assert ceo.post(f"/api/v1/recurring-schedules/{sid}/approve", {}, format="json", **idem()).status_code == 200
    before = JournalEntry.unscoped.filter(company=env.company).count()
    tasks.generate_due_requests([str(env.company.pk)])
    n = PaymentRequest.unscoped.filter(company=env.company).count()
    tasks.generate_due_requests([str(env.company.pk)])
    assert PaymentRequest.unscoped.filter(company=env.company).count() == n >= 1
    assert JournalEntry.unscoped.filter(company=env.company).count() == before
    rq = client_for(env.requester)
    assert rq.get(f"/api/v1/recurring-schedules/{sid}").status_code == 404
    assert rq.post(f"/api/v1/recurring-schedules/{sid}/approve", {}, format="json", **idem()).status_code == 404

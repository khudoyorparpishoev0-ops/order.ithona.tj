"""Зарплата: T-23 (дневная ставка), T-24 (повторная выплата), права, история ставок. Данные вымышленные."""
import datetime as dt
import uuid

import pytest
from django.db import connection

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger.models import EntryLine, JournalEntry
from apps.payroll import services
from apps.payroll.models import PayrollLine, PayrollPayout, PayrollSheet
from apps.projects.models import Budget, BudgetLine, Project
from apps.requests.tests.conftest import TODAY, D, as_user, bal
from conftest import client_for

PERIOD = TODAY.replace(day=1) - dt.timedelta(days=1)
PERIOD = PERIOD.replace(day=1)  # прошлый месяц


def key():
    return f"k-{uuid.uuid4()}"


def day(n):
    return PERIOD.replace(day=n)


def employee(env, name, department="PRODUCTION", scheme="DAILY_RATE", rate=None, since=None, **extra):
    with as_user(env.ceo):
        emp, _ = services.create_employee({"full_name": name, "department": department, "pay_scheme": scheme,
                                           **extra}, key())
        if rate:
            services.set_rate(emp.pk, since or PERIOD, D(rate))
    return emp


def timesheet(env, lines, accept=True):
    with as_user(env.engineer):
        ts, _ = services.create_timesheet({"period": PERIOD, "lines": lines}, key())
        services.submit_timesheet(ts.pk)
    if accept:
        with as_user(env.accountant):
            services.accept_timesheet(ts.pk)
    return ts


def ledger_2030(env, emp):
    """Сальдо 2030 по сотруднику: кредит − дебет."""
    rows = EntryLine.unscoped.filter(company=env.company, account__code="2030", employee_id=emp.pk)
    return sum((r.amount_base if r.side == "CREDIT" else -r.amount_base for r in rows), D("0.00"))


@pytest.fixture
def second_project(env):
    project = Project.unscoped.create(company=env.company, code="PRJ-T2", name="Объект «Тест-2»", status="ACTIVE")
    budget = Budget.unscoped.create(company=env.company, project=project, version=1, status="APPROVED",
                                    warn_threshold_pct=80)
    BudgetLine.unscoped.create(company=env.company, budget=budget, budget_item="LABOR", amount=D("5000.00"))
    return project


def test_t23_daily_rate_accrual_by_timesheet_and_separate_payout(env, second_project):
    emp = employee(env, "Монтажник Тестов", rate="150.00")
    with as_user(env.ceo):  # ставка выросла с 11-го числа: история ставок учитывается по дате работы
        services.set_rate(emp.pk, day(11), D("200.00"))
        adv, _ = services.give_advance({"employee_id": emp.pk, "amount": D("1000.00"),
                                        "money_account_id": env.acc.office.pk, "paid_on": day(5)}, key())
    assert bal(env.acc.office) == D("99000.00")
    lines = [{"employee_id": emp.pk, "date": day(d), "project_id": env.project.pk, "days": "1"} for d in range(1, 11)]
    lines += [{"employee_id": emp.pk, "date": day(d), "project_id": second_project.pk, "days": "1"}
              for d in range(11, 16)]
    lines.append({"employee_id": emp.pk, "date": day(16), "project_id": second_project.pk, "days": "0.5"})
    timesheet(env, lines)
    with as_user(env.accountant):
        sheet, created, skipped = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        assert created and skipped == []
        line = sheet.lines.get()
        # 10 дн × 150 + 5,5 дн × 200 = 1 500 + 1 100
        assert (line.days, line.accrued) == (D("15.50"), D("2600.00"))
        assert {p.project_id: p.amount for p in line.projects.all()} == {
            env.project.pk: D("1500.00"), second_project.pk: D("1100.00")}
        services.submit_sheet(sheet.pk)
        with pytest.raises(DomainError):  # бухгалтер не утверждает
            services.approve_sheet(sheet.pk)
    assert not JournalEntry.unscoped.filter(company=env.company, source_type="payroll_sheet").exists()
    with as_user(env.ceo):
        sheet = services.approve_sheet(sheet.pk)
    # Начисление — отдельная проводка без движения денег
    assert bal(env.acc.office) == D("99000.00")
    accrual = JournalEntry.unscoped.get(pk=sheet.accrual_entry_id)
    assert accrual.operation_type == "PAYROLL_ACCRUE_PROD"
    debit = {ln.project_id: ln.amount for ln in EntryLine.unscoped.filter(entry=accrual, side="DEBIT")}
    assert debit == {env.project.pk: D("1500.00"), second_project.pk: D("1100.00")}
    assert all(ln.account.code == "5020" and ln.budget_item == "LABOR"
               for ln in EntryLine.unscoped.filter(entry=accrual, side="DEBIT"))
    line = PayrollLine.unscoped.get(sheet=sheet)
    assert (line.advance_offset, line.to_pay, line.debt) == (D("1000.00"), D("1600.00"), D("1600.00"))
    assert JournalEntry.unscoped.get(pk=sheet.offset_entry_id).operation_type == "PAYROLL_ADVANCE_OFFSET"
    assert ledger_2030(env, emp) == D("1600.00")
    assert sheet.status == "APPROVED"
    with as_user(env.ceo):  # повторное утверждение ничего не начисляет
        services.approve_sheet(sheet.pk)
    assert ledger_2030(env, emp) == D("1600.00")
    # Выплата: частичная, затем остаток
    with as_user(env.cashier):
        k = key()
        body = {"money_account_id": env.acc.office.pk, "lines": [{"employee_id": emp.pk, "amount": D("600.00")}]}
        sheet, payouts, created = services.pay_out(sheet.pk, body, k)
        assert created and sheet.status == "PARTIALLY_PAID"
        _, again, created = services.pay_out(sheet.pk, body, k)  # повтор с тем же ключом
        assert not created and [p.pk for p in again] == [p.pk for p in payouts]
    assert bal(env.acc.office) == D("98400.00") and ledger_2030(env, emp) == D("1000.00")
    with as_user(env.cashier):
        sheet, _, _ = services.pay_out(sheet.pk, {"money_account_id": env.acc.office.pk, "lines": [
            {"employee_id": emp.pk, "amount": D("1000.00")}]}, key())
    assert sheet.status == "PAID" and ledger_2030(env, emp) == D("0.00")
    assert bal(env.acc.office) == D("97400.00")


def test_t24_repeated_payout_and_repeated_accrual_rejected(env):
    emp = employee(env, "Сварщик Тестов", rate="100.00")
    timesheet(env, [{"employee_id": emp.pk, "date": day(d), "project_id": env.project.pk, "days": "1"}
                    for d in range(1, 6)])
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        services.approve_sheet(sheet.pk)
    pay = {"money_account_id": env.acc.office.pk, "lines": [{"employee_id": emp.pk, "amount": D("500.00")}]}
    with as_user(env.cashier):
        with pytest.raises(DomainError) as exc:  # больше начисленного
            services.pay_out(sheet.pk, {**pay, "lines": [{"employee_id": emp.pk, "amount": D("500.01")}]}, key())
        assert exc.value.code == "payout_exceeds_accrued"
        services.pay_out(sheet.pk, pay, key())
        with pytest.raises(DomainError) as exc:  # повторная выплата новым ключом
            services.pay_out(sheet.pk, pay, key())
        assert exc.value.status_code == 409
    assert bal(env.acc.office) == D("99500.00")
    assert PayrollPayout.unscoped.filter(sheet=sheet).count() == 1
    # Повторное начисление за тот же месяц: второй табель того же сотрудника в новую ведомость не попадает
    timesheet(env, [{"employee_id": emp.pk, "date": day(20), "project_id": env.project.pk, "days": "1"}])
    with as_user(env.accountant), pytest.raises(DomainError) as exc:
        services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
    assert exc.value.code == "nothing_to_accrue"
    assert PayrollSheet.unscoped.filter(company=env.company).count() == 1
    # Защита на уровне БД: строку нельзя «переплатить» даже в обход сервиса
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollLine.unscoped.filter(sheet=sheet).update(paid=D("600.00"))


def test_office_sheet_fixed_salary_bonus_deduction(env):
    emp = employee(env, "Офис Тестова", "OFFICE", "FIXED_MONTHLY", rate="3000.00")
    no_rate = employee(env, "Без Ставки", "OFFICE", "FIXED_MONTHLY")
    piece = employee(env, "Сдельный Тестов", "OFFICE", "PIECEWORK", rate="1.00")
    with as_user(env.accountant):
        sheet, _, skipped = services.create_sheet({"period": PERIOD, "scope": "OFFICE"}, key())
        assert {(s["employee_id"], s["reason"]) for s in skipped} == {
            (no_rate.pk, "rate_not_set"), (piece.pk, "pay_scheme_not_supported")}
        line = sheet.lines.get()
        assert line.accrued == D("3000.00")
        with pytest.raises(DomainError):  # удержание без основания
            services.update_line(sheet.pk, line.pk, {"deduction": D("100.00")})
        services.update_line(sheet.pk, line.pk, {"bonus": D("500.00"), "deduction": D("200.00"),
                                                 "deduction_kind": "THIRD_PARTY", "deduction_reason": "Налог"})
        services.submit_sheet(sheet.pk)
        with pytest.raises(DomainError):  # после передачи не правится
            services.update_line(sheet.pk, line.pk, {"bonus": D("900.00")})
    with as_user(env.ceo):
        services.return_sheet(sheet.pk, "Проверьте премию")
    with as_user(env.accountant):
        services.update_line(sheet.pk, line.pk, {"bonus": D("400.00")})
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        sheet = services.approve_sheet(sheet.pk)
    accrual = JournalEntry.unscoped.get(pk=sheet.accrual_entry_id)
    assert accrual.operation_type == "PAYROLL_ACCRUE_OFFICE"
    dr = EntryLine.unscoped.get(entry=accrual, side="DEBIT")
    assert (dr.account.code, dr.amount, dr.expense_category_id) == ("6020", D("3000.00"), env.cat["OFFICE_SALARY"].pk)
    assert JournalEntry.unscoped.get(pk=sheet.bonus_entry_id).operation_type == "PAYROLL_BONUS"
    ded = EntryLine.unscoped.get(entry_id=sheet.deduction_entry_id, side="CREDIT")
    assert (ded.account.code, ded.amount) == ("2070", D("200.00"))
    assert ledger_2030(env, emp) == D("3200.00")
    # Бухгалтер платит из подотчёта, а не из кассы или банка
    with as_user(env.accountant):
        with pytest.raises(DomainError):
            services.pay_out(sheet.pk, {"money_account_id": env.acc.bank.pk,
                                        "lines": [{"employee_id": emp.pk, "amount": D("100.00")}]}, key())
        with pytest.raises(DomainError):  # на подотчёте денег нет
            services.pay_out(sheet.pk, {"money_account_id": env.acc.adv.pk,
                                        "lines": [{"employee_id": emp.pk, "amount": D("100.00")}]}, key())
    assert ledger_2030(env, emp) == D("3200.00")


def test_rate_history_is_immutable_and_director_is_not_an_employee(env):
    emp = employee(env, "Монтажник Второй", rate="120.00")
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.set_rate(emp.pk, PERIOD, D("999.00"))
        assert exc.value.code == "rate_already_set"
        with pytest.raises(DomainError) as exc:
            services.create_employee({"full_name": "Директор", "department": "OFFICE",
                                      "pay_scheme": "FIXED_MONTHLY", "user_id": env.ceo.pk}, key())
        assert exc.value.code == "director_salary_elsewhere"
    with as_user(env.accountant), pytest.raises(DomainError) as exc:
        services.set_rate(emp.pk, day(15), D("500.00"))
    assert exc.value.status_code == 404
    from django.db import transaction
    from django.db.utils import DatabaseError
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE payroll_employee_rate SET amount = 1 WHERE employee_id = %s", [emp.pk])


def test_timesheet_rules(env):
    emp = employee(env, "Монтажник Третий", rate="100.00")
    office = employee(env, "Офис Вторая", "OFFICE", "FIXED_MONTHLY", rate="2000.00")
    row = {"employee_id": emp.pk, "date": day(3), "project_id": env.project.pk, "days": "1"}
    with as_user(env.engineer):
        for bad in ([{**row, "employee_id": office.pk}], [{**row, "days": "1.5"}],
                    [{**row, "date": PERIOD - dt.timedelta(days=1)}], [row, row], []):
            with pytest.raises(DomainError):
                services.create_timesheet({"period": PERIOD, "lines": bad}, key())
        ts, _ = services.create_timesheet({"period": PERIOD, "lines": [row]}, key())
    with as_user(env.accountant):
        with pytest.raises(DomainError):  # черновик бухгалтеру не виден
            services.accept_timesheet(ts.pk)
    with as_user(env.engineer):
        services.submit_timesheet(ts.pk)
        with pytest.raises(DomainError):  # переданный табель не правится
            services.update_timesheet(ts.pk, [row])
    with as_user(env.accountant):
        services.return_timesheet(ts.pk, "Уточните дату")
    with as_user(env.engineer):
        services.update_timesheet(ts.pk, [{**row, "date": day(4)}])
        services.submit_timesheet(ts.pk)
    with as_user(env.accountant):
        assert services.accept_timesheet(ts.pk).status == "ACCEPTED"


def test_labor_budget_is_occupied_by_accrual_and_overrun_needs_ceo_flag(env):
    emp = employee(env, "Монтажник Дорогой", rate="1000.00")  # бюджет LABOR проекта — 10 000
    timesheet(env, [{"employee_id": emp.pk, "date": day(d), "project_id": env.project.pk, "days": "1"}
                    for d in range(1, 13)])  # 12 000
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.approve_sheet(sheet.pk)
        assert exc.value.code == "budget_exceeded"
        assert not JournalEntry.unscoped.filter(company=env.company, source_type="payroll_sheet").exists()
        sheet = services.approve_sheet(sheet.pk, allow_budget_overrun=True)
        assert sheet.budget_overrun
        from apps.projects import services as project_services
        assert project_services.check_budget(env.project.pk, "LABOR", D("0.00")).occupied == D("12000.00")


def test_api_roles_and_confidentiality(env, other_company):
    emp = employee(env, "Монтажник Четвёртый", rate="100.00")
    boss = employee(env, "Руководитель Тестов", "OFFICE", "FIXED_MONTHLY", is_confidential=True)
    with as_user(env.ceo):
        services.set_rate(boss.pk, PERIOD, D("9000.00"))
        hidden, _, _ = services.create_sheet({"period": PERIOD, "scope": "OFFICE", "confidential": True}, key())
    ceo, acc, eng = client_for(env.ceo), client_for(env.accountant), client_for(env.engineer)
    cashier, req = client_for(env.cashier), client_for(env.requester)
    # Главный инженер: только ФИО производственных, без ставок
    rows = eng.get("/api/v1/employees").json()["results"]
    assert [r["full_name"] for r in rows] == ["Монтажник Четвёртый"]
    assert "current_rate" not in rows[0] and "pay_scheme" not in rows[0]
    assert eng.get(f"/api/v1/employees/{emp.pk}/rates").status_code == 404
    # Бухгалтер: ставки видит, конфиденциального сотрудника и его ведомость — нет
    rows = acc.get("/api/v1/employees").json()["results"]
    assert [r["full_name"] for r in rows] == ["Монтажник Четвёртый"] and rows[0]["current_rate"] == "100.00"
    assert acc.get(f"/api/v1/employees/{boss.pk}").status_code == 404
    assert acc.get(f"/api/v1/payroll-sheets/{hidden.pk}").status_code == 404
    assert acc.get("/api/v1/payroll-sheets").json()["results"] == []
    assert ceo.get(f"/api/v1/payroll-sheets/{hidden.pk}").json()["accrued_total"] == "9000.00"
    assert acc.post("/api/v1/payroll-sheets", {"period": str(PERIOD), "scope": "OFFICE", "confidential": True},
                    format="json", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    # Остальным ролям модуля нет
    for client in (cashier, req):
        for url in ("/api/v1/employees", "/api/v1/timesheets", "/api/v1/payroll-sheets", "/api/v1/payroll/debts"):
            assert client.get(url).status_code == 404
    assert eng.get("/api/v1/payroll-sheets").status_code == 404
    assert acc.get("/api/v1/salary-advances").status_code == 404
    # Табель → ведомость → утверждение → выплата через API
    r = eng.post("/api/v1/timesheets", {"period": str(PERIOD), "lines": [
        {"employee_id": str(emp.pk), "date": str(day(2)), "project_id": str(env.project.pk), "days": "1"}]},
        format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 201, r.content
    ts = r.json()["id"]
    assert eng.post(f"/api/v1/timesheets/{ts}/accept", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    assert eng.post(f"/api/v1/timesheets/{ts}/submit", HTTP_IDEMPOTENCY_KEY=key()).status_code == 200
    assert acc.post(f"/api/v1/timesheets/{ts}/accept", HTTP_IDEMPOTENCY_KEY=key()).json()["status"] == "ACCEPTED"
    r = acc.post("/api/v1/payroll-sheets", {"period": str(PERIOD), "scope": "PRODUCTION"}, format="json",
                 HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 201, r.content
    sid = r.json()["id"]
    assert acc.post(f"/api/v1/payroll-sheets/{sid}/submit", HTTP_IDEMPOTENCY_KEY=key()).status_code == 200
    assert acc.post(f"/api/v1/payroll-sheets/{sid}/approve", {}, format="json",
                    HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    r = ceo.post(f"/api/v1/payroll-sheets/{sid}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.content
    assert acc.get("/api/v1/payroll/debts").json()["results"][0]["debt"] == "100.00"
    body = {"money_account_id": str(env.acc.office.pk), "lines": [{"employee_id": str(emp.pk), "amount": "100.00"}]}
    # кассир платит только по неконфиденциальной ведомости и только из своей кассы
    assert cashier.post(f"/api/v1/payroll-sheets/{hidden.pk}/payouts", body, format="json",
                        HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    r = cashier.post(f"/api/v1/payroll-sheets/{sid}/payouts", body, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 201 and r.json()["status"] == "PAID", r.content
    r = cashier.post(f"/api/v1/payroll-sheets/{sid}/payouts", body, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 409
    assert ceo.get("/api/v1/payroll/debts").json()["results"] == []
    # Прямой SQL под ролью: главный инженер не видит ставок и ведомостей, бухгалтер — конфиденциальных строк
    with rls_context(env.company.pk, env.engineer.pk, "CHIEF_ENGINEER"), connection.cursor() as cur:
        for table in ("payroll_employee_rate", "payroll_sheet", "payroll_sheet_line", "payroll_payout"):
            cur.execute(f"SELECT count(*) FROM {table}")  # noqa: S608 — имена таблиц заданы в тесте
            assert cur.fetchone()[0] == 0, table
    with rls_context(env.company.pk, env.accountant.pk, "ACCOUNTANT"), connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM payroll_employee WHERE is_confidential")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM payroll_sheet_line WHERE is_confidential")
        assert cur.fetchone()[0] == 0
    # Другая компания ничего не видит
    from conftest import make_user
    other = client_for(make_user(other_company, "CEO"))
    assert other.get("/api/v1/employees").json()["results"] == []
    assert other.get(f"/api/v1/payroll-sheets/{sid}").status_code == 404

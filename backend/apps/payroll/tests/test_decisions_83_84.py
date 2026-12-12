"""Решения директора №83 (предварительная ведомость) и №84 (удержание долга по подотчёту из зарплаты).
Данные вымышленные."""
import datetime as dt

import pytest

from apps.accountable import selectors as accountable_selectors
from apps.accountable import services as accountable_services
from apps.adjustments import services as adjustments
from apps.adjustments.exceptions import NotAdjustable
from apps.audit.models import AuditEvent
from apps.core.api_errors import DomainError
from apps.core.timeutils import business_today
from apps.ledger.models import EntryLine, JournalEntry
from apps.payroll import services
from apps.payroll.models import PayrollLine, PayrollSheet, PayrollSheetEvent, PayrollWithholding
from apps.payroll.tests.test_payroll import PERIOD, day, employee, key, timesheet
from apps.requests.tests.conftest import D, approved_request, as_user, upload_file
from conftest import client_for

pytestmark = pytest.mark.django_db


def entries(sheet):
    return JournalEntry.unscoped.filter(source_type="payroll_sheet", source_id=sheet.pk)


# ---------------------------------------------------------------- №83 предварительная ведомость

def current_period():
    return business_today().replace(day=1)


def test_83_preliminary_sheet_before_month_end_is_not_an_accrual(env):
    emp = employee(env, "Монтажник Пред", rate="100.00", since=current_period() - dt.timedelta(days=40))
    period = current_period()
    with as_user(env.engineer):
        ts, _ = services.create_timesheet({"period": period, "lines": [
            {"employee_id": emp.pk, "date": business_today(), "project_id": env.project.pk, "days": "1"}]}, key())
        services.submit_timesheet(ts.pk)
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": period, "scope": "PRODUCTION"}, key())
        assert sheet.is_preliminary is True
        assert sheet.lines.get().accrued == D("100.00")  # табель ещё не принят — учтён как переданный
        services.submit_sheet(sheet.pk)
    assert not entries(sheet).exists()  # ни проводки, ни занятости бюджета LABOR
    with as_user(env.ceo):
        reasons = services.final_approval_blockers(PayrollSheet.objects.get(pk=sheet.pk))
        assert {"period_not_finished", "timesheets_not_accepted"} <= set(reasons)
        with pytest.raises(DomainError) as exc:
            services.approve_sheet(sheet.pk)
    assert exc.value.code == "final_approval_blocked" and exc.value.status_code == 409
    assert set(exc.value.details["reasons"]) >= {"period_not_finished"}
    assert not entries(sheet).exists()
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "SUBMITTED"


def test_83_outdated_sheet_must_be_refreshed_then_approved_once(env):
    emp = employee(env, "Монтажник Обн", rate="100.00")
    timesheet(env, [{"employee_id": emp.pk, "date": day(1), "project_id": env.project.pk, "days": "1"}])
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        line = sheet.lines.get()
        services.update_line(sheet.pk, line.pk, {"bonus": D("50.00")})
    # Главный инженер досдал табель — ведомость устарела
    timesheet(env, [{"employee_id": emp.pk, "date": day(2), "project_id": env.project.pk, "days": "1"}])
    with as_user(env.accountant):
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        assert "sheet_outdated" in services.final_approval_blockers(PayrollSheet.objects.get(pk=sheet.pk))
        with pytest.raises(DomainError):
            services.approve_sheet(sheet.pk)
        services.return_sheet(sheet.pk, "Пересчитайте по полному табелю")
    with as_user(env.accountant):
        services.refresh_sheet(sheet.pk)[0]
        line = PayrollLine.objects.get(sheet=sheet)
        assert line.accrued == D("200.00") and line.bonus == D("50.00")  # премия сохранена
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        approved = services.approve_sheet(sheet.pk)
        assert approved.is_preliminary is False and approved.status == "APPROVED"
        services.approve_sheet(sheet.pk)  # повтор идемпотентен: второго начисления нет
    assert entries(sheet).filter(operation_type="PAYROLL_ACCRUE_PROD").count() == 1
    # Повторная ведомость за тот же период табели не возьмёт
    with as_user(env.accountant):
        with pytest.raises(DomainError) as exc:
            services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
    assert exc.value.code == "nothing_to_accrue"
    with as_user(env.ceo):
        actions = list(PayrollSheetEvent.objects.filter(sheet=sheet).values_list("action", flat=True))
    assert "payroll.sheet_refreshed" in actions and "payroll.sheet_approved" in actions


def test_83_history_and_refresh_api(env):
    emp = employee(env, "Монтажник Апи", rate="100.00")
    timesheet(env, [{"employee_id": emp.pk, "date": day(3), "project_id": env.project.pk, "days": "1"}])
    acc, eng, cashier = client_for(env.accountant), client_for(env.engineer), client_for(env.cashier)
    r = acc.post("/api/v1/payroll-sheets", {"period": str(PERIOD), "scope": "PRODUCTION"}, format="json",
                 HTTP_IDEMPOTENCY_KEY=key())
    sid = r.json()["id"]
    assert r.json()["is_preliminary"] is False and r.json()["final_approval_blockers"] == []
    assert acc.post(f"/api/v1/payroll-sheets/{sid}/refresh", HTTP_IDEMPOTENCY_KEY=key()).status_code == 200
    hist = acc.get(f"/api/v1/payroll-sheets/{sid}/history").json()["results"]
    actions = [h["action"] for h in hist]
    assert "payroll.sheet_created" in actions and "payroll.sheet_refreshed" in actions
    for client in (eng, cashier):
        assert client.get(f"/api/v1/payroll-sheets/{sid}/history").status_code == 404
        assert client.post(f"/api/v1/payroll-sheets/{sid}/refresh", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404


# ---------------------------------------------------------------- №84 удержание долга по подотчёту

def accountable_setup(env, amount="5000.00"):
    """Бухгалтер — сотрудник офиса с окладом; у него 5000 TJS под отчёт по заявке."""
    emp = employee(env, "Бухгалтер Тестова", "OFFICE", "FIXED_MONTHLY", rate="3000.00", user_id=env.accountant.pk)
    req = approved_request(env, amount="30000.00")
    with as_user(env.cashier):
        row = accountable_services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D(amount),
                                         idempotency_key=key())
    with as_user(env.accountant):
        row = accountable_services.confirm_issue(row.pk, key())
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "OFFICE"}, key())
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        sheet = services.approve_sheet(sheet.pk)
    return emp, req, row, sheet


def ask(env, sheet, emp, req, amount, user=None):
    user = user or env.accountant
    f = upload_file(user)
    with as_user(user):
        w, _ = services.request_withholding(sheet.pk, {
            "employee_id": emp.pk, "payment_request_id": req.pk, "amount": D(amount),
            "basis": "Письменное согласие сотрудника от 01.12 (вымышленное)", "file_ids": [f.pk]}, key())
    return w


def test_84_debt_shown_withholding_needs_limit_basis_document_and_ceo(env):
    emp, req, row, sheet = accountable_setup(env)
    with as_user(env.accountant):
        debt = services.accountable_debt(emp.pk)
    assert [d["amount"] for d in debt] == [D("5000.00")]
    # Без основания и без документа — отказ
    with as_user(env.accountant):
        for bad, code in (({"basis": ""}, "basis_required"), ({"file_ids": []}, "document_required")):
            data = {"employee_id": emp.pk, "payment_request_id": req.pk, "amount": D("100.00"),
                    "basis": "Основание", "file_ids": [upload_file(env.accountant).pk], **bad}
            with pytest.raises(DomainError) as exc:
                services.request_withholding(sheet.pk, data, key())
            assert exc.value.code == code
    w = ask(env, sheet, emp, req, "500.00")
    assert w.status == "REQUESTED"
    assert not JournalEntry.unscoped.filter(source_type="payroll_withholding").exists()
    # Автоматики нет: без утверждения CEO долг и зарплата не меняются; бухгалтер утвердить не может
    with as_user(env.accountant):
        with pytest.raises(DomainError):
            services.approve_withholding(w.pk)
    # Предел не задан — удержание недоступно (нормы РТ не выдумываются)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.approve_withholding(w.pk)
    assert exc.value.code == "withholding_limit_not_configured"
    with as_user(env.accountant):
        with pytest.raises(DomainError):
            services.set_withholding_limit(D("20.00"), "попытка бухгалтера")
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.set_withholding_limit(D("20.00"), "")
        assert exc.value.code == "reason_required"
        services.set_withholding_limit(D("20.00"), "Тестовое значение, юридическая проверка не проводилась")
        w = services.approve_withholding(w.pk, "Согласен")
    assert w.status == "APPROVED"
    line = PayrollLine.unscoped.get(pk=w.line_id)
    assert line.withheld == D("500.00") and line.to_pay == D("2500.00")
    entry = JournalEntry.unscoped.get(pk=w.entry_id)
    assert entry.operation_type == "PAYROLL_WITHHOLD_ACCOUNTABLE"
    lines = {(ln.account.code, ln.side): ln.amount for ln in EntryLine.unscoped.filter(entry=entry)}
    assert lines == {("2030", "DEBIT"): D("500.00"), ("1100", "CREDIT"): D("500.00")}
    with as_user(env.ceo):
        assert accountable_selectors.in_hand(req.pk, row.money_account_id) == D("4500.00")
        assert services.approve_withholding(w.pk).entry_id == entry.pk  # повтор — без второй проводки
        assert AuditEvent.objects.filter(action="payroll.withholding_limit_changed").exists()
        assert AuditEvent.objects.filter(action="payroll.withholding_approved").exists()
    assert JournalEntry.unscoped.filter(source_type="payroll_withholding").count() == 1


def test_84_partial_withholding_capped_by_limit_debt_and_salary(env):
    emp, req, row, sheet = accountable_setup(env, amount="400.00")
    with as_user(env.ceo):
        services.set_withholding_limit(D("20.00"), "Тестовое значение")  # 20 % от 3000 = 600
    big = ask(env, sheet, emp, req, "450.00")  # больше долга 400
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.approve_withholding(big.pk)
    assert exc.value.code == "withholding_exceeds_limit"
    assert exc.value.details["accountable_debt"] == "400.00" and exc.value.details["legal_limit"] == "600.00"
    first = ask(env, sheet, emp, req, "300.00")
    second = ask(env, sheet, emp, req, "300.00")  # долг останется 100 — двойного погашения нет
    with as_user(env.ceo):
        services.approve_withholding(first.pk)
        with pytest.raises(DomainError) as exc:
            services.approve_withholding(second.pk)
        assert exc.value.details["accountable_debt"] == "100.00"
        services.reject_withholding(second.pk, "Больше долга")
        services.reject_withholding(big.pk, "Больше долга")
        assert accountable_selectors.in_hand(req.pk, row.money_account_id) == D("100.00")


def test_84_reversal_restores_debt_and_salary_and_blocks_accrual_reversal(env):
    emp, req, row, sheet = accountable_setup(env)
    with as_user(env.ceo):
        services.set_withholding_limit(D("20.00"), "Тестовое значение")
    w = ask(env, sheet, emp, req, "500.00")
    with as_user(env.ceo):
        services.approve_withholding(w.pk)
        with pytest.raises(NotAdjustable):  # начисление не отменить, пока есть удержание
            services.request_correction(sheet.pk, kind="ACCRUAL", reason="Ошибка", idempotency_key=key())
    with as_user(env.accountant), pytest.raises(DomainError):
        services.request_correction(sheet.pk, kind="WITHHOLDING", withholding_id=w.pk, reason="x",
                                    idempotency_key=key())
    with as_user(env.ceo):
        adj = services.request_correction(sheet.pk, kind="WITHHOLDING", withholding_id=w.pk,
                                          reason="Сотрудник сдал отчёт", idempotency_key=key())
    w = PayrollWithholding.unscoped.get(pk=w.pk)
    assert w.status == "APPROVED"  # без решения CEO ничего не сторнируется
    with as_user(env.ceo):
        adjustments.approve_adjustment(company_id=env.company.pk, actor_id=env.ceo.pk, adjustment_id=adj.pk)
        assert accountable_selectors.in_hand(req.pk, row.money_account_id) == D("5000.00")
    w = PayrollWithholding.unscoped.get(pk=w.pk)
    line = PayrollLine.unscoped.get(pk=w.line_id)
    assert w.status == "REVERSED" and w.reversal_entry_id and line.withheld == D("0.00")
    assert line.to_pay == D("3000.00")


def test_84_api_rights_confidentiality_and_idempotency(env):
    emp, req, row, sheet = accountable_setup(env)
    ceo, acc = client_for(env.ceo), client_for(env.accountant)
    others = [client_for(u) for u in (env.cashier, env.engineer, env.requester)]
    assert acc.get("/api/v1/payroll-settings").json()["withholding_limit_percent"] is None
    assert acc.put("/api/v1/payroll-settings", {"withholding_limit_percent": "20.00", "reason": "x"},
                   format="json").status_code == 404
    r = ceo.put("/api/v1/payroll-settings", {"withholding_limit_percent": "20.00", "reason": "Тест"}, format="json")
    assert r.status_code == 200 and r.json()["withholding_limit_percent"] == "20.00"
    assert acc.get(f"/api/v1/employees/{emp.pk}/accountable-debt").json()["total"] == "5000.00"
    body = {"employee_id": str(emp.pk), "payment_request_id": str(req.pk), "amount": "200.00",
            "basis": "Согласие сотрудника", "file_ids": [str(upload_file(env.accountant).pk)]}
    k = key()
    r = acc.post(f"/api/v1/payroll-sheets/{sheet.pk}/withholdings", body, format="json", HTTP_IDEMPOTENCY_KEY=k)
    assert r.status_code == 201, r.content
    wid = r.json()["id"]
    again = acc.post(f"/api/v1/payroll-sheets/{sheet.pk}/withholdings", body, format="json", HTTP_IDEMPOTENCY_KEY=k)
    assert again.status_code == 200 and again.json()["id"] == wid
    assert acc.post(f"/api/v1/payroll-withholdings/{wid}/approve", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    for client in others:
        assert client.get(f"/api/v1/employees/{emp.pk}/accountable-debt").status_code == 404
        assert client.get("/api/v1/payroll-settings").status_code == 404
        assert client.get(f"/api/v1/payroll-sheets/{sheet.pk}/withholdings").status_code == 404
        assert client.post(f"/api/v1/payroll-withholdings/{wid}/approve",
                           HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    r = ceo.post(f"/api/v1/payroll-withholdings/{wid}/approve", {"comment": "Да"}, format="json",
                 HTTP_IDEMPOTENCY_KEY=key())
    assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["journal_entry_id"]
    assert ceo.get(f"/api/v1/payroll-sheets/{sheet.pk}").json()["withheld_total"] == "200.00"


def test_84_confidential_employee_hidden_from_accountant(env):
    boss = employee(env, "Руководитель Удерж", "OFFICE", "FIXED_MONTHLY", is_confidential=True,
                    user_id=env.cashier.pk)
    with as_user(env.accountant):
        with pytest.raises(DomainError) as exc:
            services.accountable_debt(boss.pk)
    assert exc.value.status_code == 404
    assert client_for(env.accountant).get(f"/api/v1/employees/{boss.pk}/accountable-debt").status_code == 404
    with as_user(env.ceo):
        assert services.accountable_debt(boss.pk) == []


def test_84_new_tables_have_rls(env):
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname IN "
                    "('payroll_sheet_event','payroll_settings','payroll_withholding')")
        rows = cur.fetchall()
    assert len(rows) == 3 and all(r[1] and r[2] for r in rows)

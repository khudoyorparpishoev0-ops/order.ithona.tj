"""Зарплата: исправление выплаты и начисления через утверждённую корректировку; импорт табеля из Excel.
Данные вымышленные."""
import io

import pytest
from openpyxl import Workbook, load_workbook

from apps.adjustments import services as adjustments
from apps.core.api_errors import DomainError
from apps.ledger.models import JournalEntry
from apps.payroll import selectors, services
from apps.payroll.models import (
    PayrollAccrualReversal,
    PayrollAdvance,
    PayrollLine,
    PayrollPayout,
    PayrollPayoutReversal,
    PayrollSheet,
    Timesheet,
    TimesheetImport,
)
from apps.payroll.tests.test_payroll import PERIOD, day, employee, key, ledger_2030, timesheet
from apps.requests.tests.conftest import D, as_user, bal
from conftest import client_for


def approved_sheet(env, emp, days=5, bonus=None, deduction=None):
    timesheet(env, [{"employee_id": emp.pk, "date": day(d), "project_id": env.project.pk, "days": "1"}
                    for d in range(1, days + 1)])
    with as_user(env.accountant):
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        if bonus or deduction:
            data = {}
            if bonus:
                data["bonus"] = D(bonus)
            if deduction:
                data.update(deduction=D(deduction), deduction_kind="OTHER", deduction_reason="Тестовое удержание")
            services.update_line(sheet.pk, sheet.lines.get().pk, data)
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        return services.approve_sheet(sheet.pk)


def approve(env, adj):
    with as_user(env.ceo):
        return adjustments.approve_adjustment(company_id=env.company.pk, actor_id=env.ceo.pk, adjustment_id=adj.pk)


def pay(env, sheet, emp, amount):
    with as_user(env.cashier):
        _, payouts, _ = services.pay_out(sheet.pk, {"money_account_id": env.acc.office.pk, "lines": [
            {"employee_id": emp.pk, "amount": D(amount)}]}, key())
    return payouts[0]


# ---------------------------------------------------------------- сторно выплаты

def test_payout_reversal_returns_money_and_recomputes_sheet(env):
    emp = employee(env, "Монтажник Первый", rate="100.00")
    sheet = approved_sheet(env, emp)  # начислено 500
    p1 = pay(env, sheet, emp, "200.00")
    pay(env, sheet, emp, "300.00")
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "PAID"
    assert bal(env.acc.office) == D("99500.00") and ledger_2030(env, emp) == D("0.00")
    with as_user(env.cashier):
        adj = services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p1.pk,
                                          reason="Выплата проведена ошибочно", idempotency_key=key())
    assert adj.status == "REQUESTED"
    assert bal(env.acc.office) == D("99500.00")  # до утверждения директора ничего не меняется
    adj = approve(env, adj)
    assert adj.status == "POSTED"
    assert bal(env.acc.office) == D("99700.00") and ledger_2030(env, emp) == D("200.00")
    line = PayrollLine.unscoped.get(sheet=sheet)
    assert (line.paid, line.debt) == (D("300.00"), D("200.00"))
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "PARTIALLY_PAID"
    rev = PayrollPayoutReversal.unscoped.get(payout=p1)
    assert rev.adjustment_id == adj.pk and rev.reason == "Выплата проведена ошибочно"
    assert JournalEntry.unscoped.get(pk=p1.entry_id).status == "REVERSED"
    # повторное утверждение ничего не меняет; повторно сторнировать ту же выплату нельзя
    approve(env, adj)
    assert bal(env.acc.office) == D("99700.00")
    with as_user(env.ceo), pytest.raises(DomainError):
        services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p1.pk, reason="ещё раз",
                                    idempotency_key=key())
    # освободившийся долг можно выплатить снова
    pay(env, sheet, emp, "200.00")
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "PAID" and bal(env.acc.office) == D("99500.00")


def test_payout_correction_only_by_payer_or_ceo(env):
    emp = employee(env, "Монтажник Второй", rate="100.00")
    sheet = approved_sheet(env, emp)
    p = pay(env, sheet, emp, "100.00")
    with as_user(env.accountant), pytest.raises(DomainError) as exc:  # платил кассир, не бухгалтер
        services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason="x", idempotency_key=key())
    assert exc.value.status_code == 404
    with as_user(env.cashier), pytest.raises(DomainError) as exc:  # отмена начисления — только директор
        services.request_correction(sheet.pk, kind="ACCRUAL", reason="x", idempotency_key=key())
    assert exc.value.status_code == 404
    with as_user(env.cashier), pytest.raises(DomainError) as exc:
        services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason=" ", idempotency_key=key())
    assert exc.value.code == "reason_required"
    for user in (env.requester, env.engineer):
        with as_user(user), pytest.raises(DomainError) as exc:
            services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason="x", idempotency_key=key())
        assert exc.value.status_code == 404
    with as_user(env.ceo):
        adj = services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason="x", idempotency_key=key())
    assert adj.status == "REQUESTED"


# ---------------------------------------------------------------- отмена начисления

def test_accrual_reversal_blocked_while_payouts_exist(env):
    emp = employee(env, "Монтажник Третий", rate="100.00")
    sheet = approved_sheet(env, emp)
    p = pay(env, sheet, emp, "100.00")
    with as_user(env.ceo), pytest.raises(DomainError) as exc:
        services.request_correction(sheet.pk, kind="ACCRUAL", reason="Ошибка в табеле", idempotency_key=key())
    assert exc.value.status_code in (409, 422)
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "PARTIALLY_PAID"
    with as_user(env.ceo):
        approve(env, services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason="Сначала выплата",
                                                 idempotency_key=key()))
        adj = services.request_correction(sheet.pk, kind="ACCRUAL", reason="Ошибка в табеле", idempotency_key=key())
    approve(env, adj)
    assert PayrollSheet.unscoped.get(pk=sheet.pk).status == "DRAFT"
    assert bal(env.acc.office) == D("100000.00") and ledger_2030(env, emp) == D("0.00")


def test_accrual_reversal_reverses_all_parts_and_releases_budget(env):
    emp = employee(env, "Монтажник Четвёртый", rate="100.00")
    with as_user(env.ceo):
        adv, _ = services.give_advance({"employee_id": emp.pk, "amount": D("150.00"),
                                        "money_account_id": env.acc.office.pk, "paid_on": day(2)}, key())
    sheet = approved_sheet(env, emp, bonus="50.00", deduction="20.00")
    old = {f: getattr(sheet, f) for f in ("accrual_entry_id", "bonus_entry_id", "deduction_entry_id",
                                          "offset_entry_id")}
    assert all(old.values())
    assert selectors.labor_occupancy(env.project.pk, "LABOR") == D("550.00")  # начисление с премией
    assert ledger_2030(env, emp) == D("380.00")  # 500 + 50 − 20 − 150
    assert PayrollAdvance.unscoped.get(pk=adv.pk).offset_total == D("150.00")
    with as_user(env.ceo):
        adj = services.request_correction(sheet.pk, kind="ACCRUAL", reason="Неверный табель", idempotency_key=key())
    adj = approve(env, adj)
    assert adj.status == "POSTED"
    sheet = PayrollSheet.unscoped.get(pk=sheet.pk)
    assert (sheet.status, sheet.accrual_round, sheet.accrual_entry_id, sheet.approved_at) == ("DRAFT", 1, None, None)
    assert "Неверный табель" in sheet.return_comment
    assert all(JournalEntry.unscoped.get(pk=pk).status == "REVERSED" for pk in old.values())
    assert ledger_2030(env, emp) == D("0.00")
    assert selectors.labor_occupancy(env.project.pk, "LABOR") == D("0.00")
    assert PayrollAdvance.unscoped.get(pk=adv.pk).offset_total == D("0.00")
    assert PayrollLine.unscoped.get(sheet=sheet).advance_offset == D("0.00")
    assert PayrollAccrualReversal.unscoped.get(sheet=sheet).accrual_round == 0
    assert bal(env.acc.office) == D("99850.00")  # аванс остался выданным
    # все проводки ведомости сбалансированы в сумме: расход по проекту обнулён
    from apps.ledger.models import EntryLine
    rows = EntryLine.unscoped.filter(company=env.company, account__code="5020", project_id=env.project.pk)
    assert sum((r.amount_base if r.side == "DEBIT" else -r.amount_base for r in rows), D("0.00")) == D("0.00")
    # повторное утверждение корректировки ничего не меняет
    approve(env, adj)
    assert PayrollSheet.unscoped.get(pk=sheet.pk).accrual_round == 1
    # исправленная ведомость утверждается заново — новые проводки, без конфликта ключей
    with as_user(env.accountant):
        services.update_line(sheet.pk, sheet.lines.get().pk, {"bonus": D("0.00"), "deduction": D("0.00")})
        services.submit_sheet(sheet.pk)
    with as_user(env.ceo):
        sheet = services.approve_sheet(sheet.pk)
    assert sheet.status == "APPROVED" and sheet.accrual_entry_id not in old.values()
    assert ledger_2030(env, emp) == D("350.00")  # 500 − аванс 150
    assert selectors.labor_occupancy(env.project.pk, "LABOR") == D("500.00")


def test_parts_and_advance_not_adjustable_separately(env):
    emp = employee(env, "Монтажник Пятый", rate="100.00")
    with as_user(env.ceo):
        adv, _ = services.give_advance({"employee_id": emp.pk, "amount": D("100.00"),
                                        "money_account_id": env.acc.office.pk, "paid_on": day(2)}, key())
    sheet = approved_sheet(env, emp, bonus="50.00")
    for entry_id in (sheet.bonus_entry_id, sheet.offset_entry_id, adv.entry_id):
        with pytest.raises(DomainError):
            adjustments.request_adjustment(company_id=env.company.pk, actor_id=env.ceo.pk,
                                           target_type="journal_entry", target_id=entry_id, reason="x",
                                           idempotency_key=key())
    assert ledger_2030(env, emp) == D("450.00")


def test_handler_failure_rolls_back_whole_adjustment(env, monkeypatch):
    emp = employee(env, "Монтажник Шестой", rate="100.00")
    sheet = approved_sheet(env, emp)
    p = pay(env, sheet, emp, "100.00")
    with as_user(env.ceo):
        adj = services.request_correction(sheet.pk, kind="PAYOUT", payout_id=p.pk, reason="x", idempotency_key=key())

    def boom(*a, **kw):
        raise RuntimeError("сбой обработчика")

    monkeypatch.setattr(services, "after_entry_reversal", boom)
    with pytest.raises(RuntimeError):
        approve(env, adj)
    assert bal(env.acc.office) == D("99900.00")
    assert JournalEntry.unscoped.get(pk=p.entry_id).status == "POSTED"
    assert PayrollLine.unscoped.get(sheet=sheet).paid == D("100.00")
    assert not PayrollPayoutReversal.unscoped.filter(payout=p).exists()


def test_corrections_api(env):
    emp = employee(env, "Монтажник Седьмой", rate="100.00")
    sheet = approved_sheet(env, emp)
    p = pay(env, sheet, emp, "100.00")
    url = f"/api/v1/payroll-sheets/{sheet.pk}/corrections"
    body = {"kind": "PAYOUT", "payout_id": str(p.pk), "reason": "Ошибочная выплата"}
    for user in (env.requester, env.engineer):
        assert client_for(user).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    assert client_for(env.accountant).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=key()).status_code == 404
    k = key()
    r = client_for(env.cashier).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=k)
    assert r.status_code == 201 and r.json()["status"] == "REQUESTED"
    again = client_for(env.cashier).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=k)
    assert again.json()["adjustment_id"] == r.json()["adjustment_id"]
    ok = client_for(env.ceo).post(f"/api/v1/adjustments/{r.json()['adjustment_id']}/approve", {"comment": "ок"},
                                  format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert ok.status_code == 200, ok.content
    assert bal(env.acc.office) == D("100000.00")
    got = client_for(env.ceo).get(f"/api/v1/payroll-sheets/{sheet.pk}").json()
    assert got["status"] == "APPROVED" and got["paid_total"] == "0.00" and got["accrual_round"] == 0


# ---------------------------------------------------------------- импорт табеля

def xlsx(rows, header=services.IMPORT_HEADER):
    wb = Workbook()
    ws = wb.active
    ws.append(list(header))
    for row in rows:
        ws.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload(user, content, name="tabel.xlsx", period=PERIOD):
    f = io.BytesIO(content)
    f.name = name
    return client_for(user).post("/api/v1/timesheets/import", {"period": period.isoformat(), "file": f},
                                 format="multipart", HTTP_IDEMPOTENCY_KEY=key())


def test_import_template_matches_parser(env):
    r = client_for(env.engineer).get("/api/v1/timesheets/import-template")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    assert tuple(c.value for c in ws[1]) == services.IMPORT_HEADER
    for user in (env.ceo, env.accountant, env.cashier, env.requester):
        assert client_for(user).get("/api/v1/timesheets/import-template").status_code == 404


def test_import_creates_timesheet_and_repeat_does_not_duplicate(env):
    a = employee(env, "Иванов Тест Тестович", rate="100.00")
    b = employee(env, "Петров Тест Тестович", rate="120.00")
    content = xlsx([("Иванов Тест Тестович", day(1), "PRJ-T1", 1),
                    ("  иванов  тест тестович ", day(2).strftime("%d.%m.%Y"), "prj-t1", 0.5),
                    ("Петров Тест Тестович", day(1), "PRJ-T1", "1")])
    r = upload(env.engineer, content)
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["status"] == "DRAFT" and len(body["lines"]) == 3
    got = sorted((ln["employee_id"], ln["date"], ln["days"]) for ln in body["lines"])
    assert got == sorted([(str(a.pk), day(1).isoformat(), "1.00"), (str(a.pk), day(2).isoformat(), "0.50"),
                          (str(b.pk), day(1).isoformat(), "1.00")])
    # T-22: тот же файл повторно (новый ключ идемпотентности) — табель не дублируется
    again = upload(env.engineer, content, name="copy.xlsx")
    assert again.status_code == 200 and again.json()["id"] == body["id"]
    assert Timesheet.unscoped.filter(company=env.company).count() == 1
    assert TimesheetImport.unscoped.filter(company=env.company).count() == 1


def test_import_with_errors_creates_nothing_and_lists_rows(env):
    employee(env, "Иванов Тест Тестович", rate="100.00")
    employee(env, "Офисный Тест", department="OFFICE", scheme="FIXED_MONTHLY", rate="3000.00")
    other_month = (PERIOD.replace(day=1) - (day(2) - day(1))).replace(day=3)
    content = xlsx([("Иванов Тест Тестович", day(1), "PRJ-T1", 1),          # 2 верная
                    ("Неизвестный Сотрудник", day(1), "PRJ-T1", 1),         # 3 нет сотрудника
                    ("Иванов Тест Тестович", day(2), "PRJ-НЕТ", 1),         # 4 нет объекта
                    ("Иванов Тест Тестович", "не дата", "PRJ-T1", 1),       # 5 дата
                    ("Иванов Тест Тестович", day(3), "PRJ-T1", 1.5),        # 6 дни > 1
                    ("Иванов Тест Тестович", other_month, "PRJ-T1", 1),     # 7 чужой месяц
                    ("Офисный Тест", day(4), "PRJ-T1", 1),                  # 8 офисный сотрудник
                    ("Иванов Тест Тестович", day(1), "PRJ-T1", 1)])         # 9 повтор строки 2
    r = upload(env.engineer, content)
    assert r.status_code == 422, r.content
    err = r.json()
    text = str(err)
    assert "import_errors" in text
    rows = {e["row"] for e in _errors(err)}
    assert rows == {3, 4, 5, 6, 7, 8, 9}
    assert not Timesheet.unscoped.filter(company=env.company).exists()
    assert not TimesheetImport.unscoped.filter(company=env.company).exists()


def _errors(payload):
    """Перечень ошибок из тела ответа независимо от обёртки формата ошибок."""
    if isinstance(payload, dict):
        if isinstance(payload.get("errors"), list):
            return payload["errors"]
        for v in payload.values():
            found = _errors(v)
            if found:
                return found
    return []


def test_import_rejects_bad_files_and_other_roles(env):
    employee(env, "Иванов Тест Тестович", rate="100.00")
    good = xlsx([("Иванов Тест Тестович", day(1), "PRJ-T1", 1)])
    assert upload(env.engineer, b"this is not excel", name="x.xlsx").status_code == 422
    assert upload(env.engineer, xlsx([], header=("ФИО", "Дата", "Объект", "Дни"))).status_code == 422
    assert upload(env.engineer, xlsx([])).status_code == 422
    for user in (env.ceo, env.accountant, env.cashier, env.requester):
        assert upload(user, good).status_code == 404
    assert not Timesheet.unscoped.filter(company=env.company).exists()
    assert upload(env.engineer, good).status_code == 201


def test_imported_timesheet_feeds_payroll(env):
    emp = employee(env, "Иванов Тест Тестович", rate="100.00")
    r = upload(env.engineer, xlsx([("Иванов Тест Тестович", day(d), "PRJ-T1", 1) for d in range(1, 4)]))
    ts_id = r.json()["id"]
    with as_user(env.engineer):
        services.submit_timesheet(ts_id)
    with as_user(env.accountant):
        services.accept_timesheet(ts_id)
        sheet, _, _ = services.create_sheet({"period": PERIOD, "scope": "PRODUCTION"}, key())
        line = sheet.lines.get()
    assert (line.employee_id, line.accrued) == (emp.pk, D("300.00"))


def test_new_tables_have_rls(env):
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname IN "
                    "('payroll_payout_reversal','payroll_accrual_reversal','payroll_timesheet_import')")
        rows = cur.fetchall()
    assert len(rows) == 3 and all(r[1] and r[2] for r in rows)
    assert PayrollPayout  # импорт используется в других проверках модуля

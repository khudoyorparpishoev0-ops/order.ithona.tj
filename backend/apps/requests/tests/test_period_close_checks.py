"""Чек-лист закрытия периода от модулей AGENT-03 (WORKFLOWS §9.1). Данные вымышленные.
- «Нет оплат over_limit без решения CEO» — блокирует; после дополнительного утверждения — только показ.
- «Ведомости за период утверждены» — предупреждение; «Начислены проценты по займам» — предупреждение."""
import datetime as dt
import uuid

from apps.ledger import hooks as ledger_hooks
from apps.loans import services as loan_services
from apps.payroll.models import PayrollSheet
from apps.requests import services
from apps.requests.tests.conftest import TODAY, D, approved_request, as_user, pay


def key():
    return f"k-{uuid.uuid4()}"


def month(on=TODAY):
    start = on.replace(day=1)
    end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    return start, end


def issues(env, period_type="MONTH", on=TODAY):
    start, end = month(on)
    with as_user(env.ceo):
        return {i.code: i for i in ledger_hooks.run_close_checks(env.company.pk, period_type, start, end)}


def test_over_limit_without_ceo_decision_blocks_close(env):
    req = approved_request(env, amount="5000.00")
    pay(env, env.cashier, req, "6000.00", performed_outside_platform=True, violation_reason="Цена выросла на месте")
    found = issues(env)
    issue = found["payments_over_limit_without_ceo_decision"]
    assert issue.blocking and issue.count == 1 and str(req.pk) in map(str, issue.items)
    assert "payments_over_limit" not in found
    assert "payments_over_limit_without_ceo_decision" not in issues(env, "DAY")  # чек-лист дня его не содержит
    with as_user(env.ceo):
        services.approve_additional(req.pk, new_amount=D("6000.00"), comment="Согласовано")
    found = issues(env)
    assert "payments_over_limit_without_ceo_decision" not in found
    assert not found["payments_over_limit"].blocking and found["payments_over_limit"].count == 1


def test_unapproved_payroll_sheet_is_warning(env):
    start, _ = month()
    PayrollSheet.unscoped.create(company=env.company, number=1, period=start, scope="OFFICE", status="DRAFT",
                                 created_by=env.accountant, is_preliminary=True, idempotency_key=key())
    issue = issues(env)["payroll_sheets_not_approved"]
    assert not issue.blocking and issue.count == 1
    PayrollSheet.unscoped.filter(company=env.company).update(status="APPROVED")
    assert "payroll_sheets_not_approved" not in issues(env)


def test_loan_interest_not_accrued_is_warning(env):
    start, end = month(TODAY.replace(day=1) - dt.timedelta(days=1))  # прошлый месяц: начислить можно по его конец
    issued = start - dt.timedelta(days=40)
    with as_user(env.ceo):
        loan, _ = loan_services.create_loan(
            {"lender": "Банк «Тестовый»", "lender_kind": "BANK", "principal": D("36500.00"), "currency": "TJS",
             "interest_method": "SIMPLE", "interest_rate": D("10"), "issued_at": issued,
             "due_date": end + dt.timedelta(days=365)}, key())
        loan_services.draw_down(loan.pk, {"amount": D("36500.00"), "money_account_id": env.acc.bank.pk,
                                          "received_on": issued}, key())
    issue = issues(env, on=end)["loan_interest_not_accrued"]
    assert not issue.blocking and issue.count == 1
    with as_user(env.ceo):
        loan_services.accrue_interest(loan.pk, {"accrue_to": end}, key())
    assert "loan_interest_not_accrued" not in issues(env, on=end)

"""A3-09: параллельные команды директора с разных денежных счетов не выводят 2050/2030 в минус (fin_app, RLS)."""
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.director import services
from apps.ledger.models import JournalEntry
from apps.payroll.models import Employee
from apps.requests.tests.conftest import D, as_user
from apps.treasury.tests.test_concurrency import run_parallel

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def key():
    return f"k-{uuid.uuid4()}"


def test_parallel_owner_loan_repayments_from_two_accounts_cannot_overdraw_2050(env):
    with as_user(env.ceo):
        services.register("owner_loan", {"money_account_id": env.acc.office.pk, "amount": D("1000.00"),
                                         "basis": "Заём"}, key())

    def repay(account):
        def run():
            with rls_context(env.company.pk, env.ceo.pk, "CEO"):
                return services.register("owner_loan_repayment", {"money_account_id": account.pk,
                                                                  "amount": D("700.00"), "basis": "Возврат"}, key())
        return run

    results = run_parallel([repay(env.acc.office), repay(env.acc.bank)])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and isinstance(failed[0], DomainError) and failed[0].code == "exceeds_owner_loans", results
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="OWNER_LOAN_REPAY").count() == 1


def test_parallel_salary_payout_and_offset_cannot_exceed_accrual(env):
    Employee.unscoped.create(company=env.company, full_name="Директор (тест)", department="OFFICE",
                             pay_scheme="FIXED_MONTHLY", user=env.ceo, is_confidential=True, created_by=env.ceo,
                             idempotency_key=key())
    with as_user(env.ceo):
        services.accrue_salary({"amount": D("1000.00"), "period": "2027-01-01", "basis": "Оклад"}, key())

    def pay():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.pay_salary({"money_account_id": env.acc.office.pk, "amount": D("800.00"),
                                        "basis": "Выплата"}, key())

    def offset():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.offset_salary({"amount": D("800.00"), "basis": "Зачёт"}, key())

    results = run_parallel([pay, offset])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and failed[0].code == "exceeds_salary_due", results
    assert JournalEntry.unscoped.filter(company=env.company,
                                        operation_type__in=("DIR_SALARY_PAY", "DIR_SALARY_OFFSET")).count() == 1


def test_parallel_salary_offsets_cannot_exceed_accrual(env):
    """Зачёты без движения денег не берут блокировку денежного счёта — их сериализует только блокировка модуля."""
    Employee.unscoped.create(company=env.company, full_name="Директор (тест)", department="OFFICE",
                             pay_scheme="FIXED_MONTHLY", user=env.ceo, is_confidential=True, created_by=env.ceo,
                             idempotency_key=key())
    with as_user(env.ceo):
        services.accrue_salary({"amount": D("1000.00"), "period": "2027-01-01", "basis": "Оклад"}, key())

    def offset():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.offset_salary({"amount": D("800.00"), "basis": "Зачёт"}, key())

    results = run_parallel([offset, offset, offset])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 2 and all(f.code == "exceeds_salary_due" for f in failed), results
    assert JournalEntry.unscoped.filter(company=env.company, operation_type="DIR_SALARY_OFFSET").count() == 1

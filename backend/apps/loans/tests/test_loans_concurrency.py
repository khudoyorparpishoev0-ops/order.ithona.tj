"""Займы: параллельные погашения не уменьшают основной долг ниже нуля и не проводятся дважды.
Данные вымышленные."""
import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger.models import JournalEntry
from apps.loans import services
from apps.loans.models import Loan
from apps.loans.tests.test_loans import START, key, make_loan
from apps.requests.tests.conftest import D, as_user
from apps.treasury.tests.test_concurrency import run_parallel

pytestmark = [pytest.mark.django_db(transaction=True, serialized_rollback=True), pytest.mark.concurrency]


def drawn(env, amount="36500.00"):
    loan = make_loan(env)
    with as_user(env.ceo):
        services.draw_down(loan.pk, {"amount": D(amount), "money_account_id": env.acc.bank.pk,
                                     "received_on": START}, key())
    return loan


def repay_all(env, loan, k):
    def run():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.repay(loan.pk, {"principal_amount": D("36500.00"), "money_account_id": env.acc.bank.pk,
                                            "paid_on": START}, k)
    return run


def principal_entries(loan):
    return JournalEntry.unscoped.filter(source_type="loan", source_id=loan.pk, operation_type="LOAN_PRINCIPAL_PAY")


def test_parallel_full_repayments_post_once(env):
    loan = drawn(env)
    results = run_parallel([repay_all(env, loan, key()), repay_all(env, loan, key())])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1, results
    assert isinstance(failed[0], DomainError) and failed[0].code == "exceeds_outstanding"
    assert principal_entries(loan).count() == 1
    assert Loan.unscoped.get(pk=loan.pk).outstanding_principal == D("0.00")


def test_parallel_same_key_repayment_is_idempotent(env):
    loan = drawn(env)
    k = key()
    results = run_parallel([repay_all(env, loan, k), repay_all(env, loan, k)])
    assert not [r for r in results if isinstance(r, Exception)], results
    assert principal_entries(loan).count() == 1

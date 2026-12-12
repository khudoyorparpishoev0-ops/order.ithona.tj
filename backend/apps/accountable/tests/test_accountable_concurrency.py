"""Подотчёт: параллельные выдачи по одной заявке не превышают утверждённую сумму. Данные вымышленные."""
import pytest

from apps.accountable import services
from apps.accountable.models import AccountableIssue
from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.requests.tests.conftest import D, approved_request, bal, key
from apps.treasury.tests.test_concurrency import run_parallel

pytestmark = [pytest.mark.django_db(transaction=True, serialized_rollback=True), pytest.mark.concurrency]


def test_parallel_issues_do_not_exceed_approved_amount(env):
    req = approved_request(env, amount="10000.00")
    office_before = bal(env.acc.office)

    def give():
        with rls_context(env.company.pk, env.cashier.pk, "CASHIER"):
            return services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D("6000.00"),
                                  idempotency_key=key())

    results = run_parallel([give, give])
    ok = [r for r in results if isinstance(r, AccountableIssue)]
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 1 and len(failed) == 1, results
    assert isinstance(failed[0], DomainError) and failed[0].code == "exceeds_approved_amount"
    assert AccountableIssue.unscoped.filter(request_id=req.pk).exclude(status="CANCELLED").count() == 1
    assert bal(env.acc.office) == office_before - D("6000.00")


def test_parallel_same_key_issue_is_idempotent(env):
    req = approved_request(env, amount="10000.00")
    k = key()

    def give():
        with rls_context(env.company.pk, env.cashier.pk, "CASHIER"):
            return services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D("3000.00"), idempotency_key=k)

    results = run_parallel([give, give])
    rows = [r for r in results if isinstance(r, AccountableIssue)]
    assert rows and len({r.pk for r in rows}) == 1, results
    assert AccountableIssue.unscoped.filter(request_id=req.pk).count() == 1

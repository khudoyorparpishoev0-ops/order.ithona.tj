"""№84: параллельные решения CEO не погашают долг по подотчёту дважды. Данные вымышленные."""
import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger.models import JournalEntry
from apps.payroll import services
from apps.payroll.models import PayrollLine, PayrollWithholding
from apps.payroll.tests.test_decisions_83_84 import accountable_setup, ask
from apps.requests.tests.conftest import D, as_user
from apps.treasury.tests.test_concurrency import run_parallel

pytestmark = [pytest.mark.django_db(transaction=True, serialized_rollback=True), pytest.mark.concurrency]


def test_parallel_withholdings_do_not_repay_debt_twice(env):
    emp, req, row, sheet = accountable_setup(env, amount="400.00")
    with as_user(env.ceo):
        services.set_withholding_limit(D("50.00"), "Тестовое значение")  # предел 1500 — не мешает
    a, b = ask(env, sheet, emp, req, "300.00"), ask(env, sheet, emp, req, "300.00")

    def decide(w):
        def run():
            with rls_context(env.company.pk, env.ceo.pk, "CEO"):
                return services.approve_withholding(w.pk)
        return run

    results = run_parallel([decide(a), decide(b)])
    ok = [r for r in results if isinstance(r, PayrollWithholding)]
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 1 and len(failed) == 1, results
    assert isinstance(failed[0], DomainError) and failed[0].code == "withholding_exceeds_limit"
    assert JournalEntry.unscoped.filter(source_type="payroll_withholding").count() == 1
    assert PayrollLine.unscoped.get(pk=a.line_id).withheld == D("300.00")


def test_parallel_double_approval_of_same_withholding_posts_once(env):
    emp, req, row, sheet = accountable_setup(env)
    with as_user(env.ceo):
        services.set_withholding_limit(D("20.00"), "Тестовое значение")
    w = ask(env, sheet, emp, req, "500.00")

    def run():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.approve_withholding(w.pk)

    results = run_parallel([run, run])
    assert all(isinstance(r, PayrollWithholding) for r in results), results
    assert JournalEntry.unscoped.filter(source_type="payroll_withholding").count() == 1
    assert PayrollLine.unscoped.get(pk=w.line_id).withheld == D("500.00")

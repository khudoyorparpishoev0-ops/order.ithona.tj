"""T-34 для заявок: параллельные оплаты и утверждения на отдельных соединениях PostgreSQL (роль fin_app, RLS)."""
import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger.models import JournalEntry
from apps.requests import selectors, services
from apps.requests.models import Payment, PaymentRequest
from apps.treasury.tests.test_concurrency import run_parallel

from .conftest import D, approved_request, as_user, bal, key, make_request

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def test_two_concurrent_payments_do_not_exceed_approved_amount(env):
    req = approved_request(env, amount="10000.00")
    cashier = env.cashier

    def pay():
        with rls_context(env.company.pk, cashier.pk, "CASHIER"):
            return services.pay(req.pk, money_account_id=env.acc.office.pk, amount=D("7000.00"),
                                idempotency_key=key(), confirm_not_duplicate=True, comment="параллельно")

    results = run_parallel([pay, pay])
    ok = [r for r in results if isinstance(r, tuple)]
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 1 and len(failed) == 1, results
    assert isinstance(failed[0], DomainError) and failed[0].code == "exceeds_approved_amount", results
    req = PaymentRequest.unscoped.get(pk=req.pk)
    assert req.paid_total == D("7000.00") and bal(env.acc.office) == D("93000.00")
    assert Payment.unscoped.filter(request=req).count() == 1
    assert JournalEntry.unscoped.filter(source_id=req.pk, operation_type="PAY_CASHIER").count() == 1


def test_same_idempotency_key_in_parallel_posts_once(env):
    req = approved_request(env, amount="10000.00")
    k = key()

    def pay():
        with rls_context(env.company.pk, env.cashier.pk, "CASHIER"):
            return services.pay(req.pk, money_account_id=env.acc.office.pk, amount=D("3000.00"), idempotency_key=k)

    results = run_parallel([pay, pay])
    assert all(isinstance(r, tuple) for r in results), results
    assert results[0][0].pk == results[1][0].pk
    assert Payment.unscoped.filter(request=req).count() == 1 and bal(env.acc.office) == D("97000.00")


def test_two_concurrent_approvals_do_not_exceed_budget(env):
    ceo = env.ceo
    pair = [make_request(env, env.accountant, "30000.00") for _ in range(2)]
    for r in pair:
        with as_user(env.accountant):
            services.submit(r.pk)

    def approve(pk):
        def run():
            with rls_context(env.company.pk, ceo.pk, "CEO"):
                return services.approve(pk)
        return run

    results = run_parallel([approve(pair[0].pk), approve(pair[1].pk)])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and failed[0].code == "budget_exceeded", results  # лимит статьи 50 000
    assert selectors.budget_occupancy(env.project.pk, "MATERIALS") == D("30000.00")


def test_concurrent_approvals_without_budget_line_are_serialized(env):
    """Статьи TRANSPORT в бюджете нет: блокировать строку нельзя, очередь держит блокировка бюджета."""
    ceo = env.ceo
    pair = [make_request(env, env.accountant, "1000.00", budget_item="TRANSPORT") for _ in range(2)]
    for r in pair:
        with as_user(env.accountant):
            services.submit(r.pk)

    def approve(pk):
        def run():
            with rls_context(env.company.pk, ceo.pk, "CEO"):
                return services.approve(pk, allow_budget_overrun=True, overrun_reason="нет статьи в бюджете")
        return run

    results = run_parallel([approve(pair[0].pk), approve(pair[1].pk)])
    assert all(isinstance(r, tuple) for r in results), results
    from apps.projects.models import BudgetOverrunApproval

    amounts = sorted(BudgetOverrunApproval.unscoped.filter(project=env.project, budget_item="TRANSPORT")
                     .values_list("amount", flat=True))
    # второе утверждение увидело первое: разрешённое превышение покрывает обе заявки, а не одну
    assert amounts == [D("1000.00"), D("2000.00")]
    assert selectors.budget_occupancy(env.project.pk, "TRANSPORT") == D("2000.00")

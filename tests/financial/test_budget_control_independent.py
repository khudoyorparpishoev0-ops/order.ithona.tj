"""Независимая проверка бюджетного контроля (решения директора №8, №28, №30; ТЗ §17).

Занятость подаётся тестовым провайдером: модуль заявок ещё не подключён.
"""

import threading
import time
import uuid
from decimal import Decimal as D

import pytest
from django.db import close_old_connections, connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.core.api_errors import DomainError
from apps.core.context import company_context

pr = pytest.importorskip("apps.projects.services")


@pytest.fixture
def ceo_ctx(company, users):
    with company_context(company.pk, user_id=users["CEO"].pk, role="CEO"):
        yield users["CEO"]


@pytest.fixture
def occupancy():
    """Тестовый провайдер занятости: {(project_id, статья): сумма}."""
    data = {}
    pr.register_occupancy_provider(lambda project_id, item, exclude_request_id=None: data.get((project_id, item), D(0)))
    yield data
    pr.reset_occupancy_provider()


def _project(lines=None, threshold=80, approve=True):
    project, _ = pr.create_project(name=f"Объект {uuid.uuid4().hex[:6]}")
    pr.change_status(project.pk, "activate")
    if lines is not None:
        budget, _ = pr.create_budget(project, [{"budget_item": k, "amount": D(v)} for k, v in lines.items()], threshold)
        if approve:
            pr.approve_budget(budget.pk)
    return project


@pytest.mark.django_db
@pytest.mark.parametrize(
    "amount,state,overrun",
    [
        ("0.00", "OK", "0.00"),
        ("799.99", "OK", "0.00"),
        ("800.00", "WARN", "0.00"),  # ровно порог предупреждения 80 %
        ("999.99", "WARN", "0.00"),
        ("1000.00", "WARN", "0.00"),  # ровно лимит — ещё не превышение
        ("1000.01", "EXCEEDED", "0.01"),  # лимит + 0.01
        ("2500.00", "EXCEEDED", "1500.00"),
    ],
)
def test_boundaries_on_empty_budget_line(amount, state, overrun, ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    check = pr.check_budget(project.pk, "MATERIALS", D(amount))
    assert (check.state, check.overrun, check.limit, check.has_budget) == (state, D(overrun), D("1000.00"), True)
    assert all(isinstance(v, D) for v in (check.limit, check.occupied, check.available, check.requested, check.overrun))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "occupied,amount,state,available",
    [
        ("300.00", "499.99", "OK", "700.00"),
        ("300.00", "500.00", "WARN", "700.00"),
        ("300.00", "700.00", "WARN", "700.00"),
        ("300.00", "700.01", "EXCEEDED", "700.00"),
        ("1000.00", "0.01", "EXCEEDED", "0.00"),
        ("1200.00", "0.00", "EXCEEDED", "-200.00"),  # уже занято больше лимита
    ],
)
def test_boundaries_with_existing_occupancy(occupied, amount, state, available, ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    occupancy[(project.pk, "MATERIALS")] = D(occupied)
    check = pr.check_budget(project.pk, "MATERIALS", D(amount))
    assert (check.state, check.available, check.occupied) == (state, D(available), D(occupied))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "threshold,amount,state",
    [
        (100, "999.99", "OK"),
        (100, "1000.00", "WARN"),
        (1, "10.00", "WARN"),
        (1, "9.99", "OK"),
        (50, "500.00", "WARN"),
        (50, "499.99", "OK"),
    ],
)
def test_warning_threshold_is_configurable(threshold, amount, state, ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"}, threshold=threshold)
    assert pr.check_budget(project.pk, "MATERIALS", D(amount)).state == state


@pytest.mark.django_db
def test_labor_is_a_separate_budget_item(ceo_ctx, occupancy):
    """Решение №8: «Оплата труда» — самостоятельная статья со своим лимитом."""
    project = _project({"MATERIALS": "1000.00", "LABOR": "500.00"})
    occupancy[(project.pk, "MATERIALS")] = D("1000.00")
    assert pr.check_budget(project.pk, "LABOR", D("500.00")).state == "WARN"
    assert pr.check_budget(project.pk, "LABOR", D("500.01")).state == "EXCEEDED"
    occupancy[(project.pk, "LABOR")] = D("500.00")
    assert pr.check_budget(project.pk, "MATERIALS", D("0.01")).state == "EXCEEDED"
    assert pr.check_budget(project.pk, "LABOR", D("0.01")).overrun == D("0.01")


@pytest.mark.django_db
def test_project_without_budget_is_exceeded(ceo_ctx, occupancy):
    project = _project(None)
    check = pr.check_budget(project.pk, "MATERIALS", D("0.01"))
    assert (check.state, check.has_budget, check.limit) == ("EXCEEDED", False, D("0.00"))
    with pytest.raises(DomainError) as exc:
        pr.ensure_within_budget(project.pk, "MATERIALS", D("0.01"), uuid.uuid4())
    assert exc.value.code == "budget_exceeded"


@pytest.mark.django_db
def test_draft_budget_and_missing_line_give_no_limit(ceo_ctx, occupancy):
    draft_only = _project({"MATERIALS": "1000.00"}, approve=False)
    assert pr.check_budget(draft_only.pk, "MATERIALS", D("1.00")).state == "EXCEEDED"
    project = _project({"MATERIALS": "1000.00"})
    check = pr.check_budget(project.pk, "TRANSPORT", D("1.00"))
    assert (check.state, check.has_budget) == ("EXCEEDED", False)


@pytest.mark.django_db
def test_new_approved_version_replaces_limit_and_draft_does_not(ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    draft, _ = pr.create_budget(project, [{"budget_item": "MATERIALS", "amount": D("300.00")}], 80)
    assert pr.check_budget(project.pk, "MATERIALS", D("900.00")).state == "WARN"  # черновик не действует
    pr.approve_budget(draft.pk)
    check = pr.check_budget(project.pk, "MATERIALS", D("900.00"))
    assert (check.state, check.limit, check.overrun) == ("EXCEEDED", D("300.00"), D("600.00"))


@pytest.mark.django_db
def test_budget_of_other_project_is_not_used(ceo_ctx, occupancy):
    rich = _project({"MATERIALS": "100000.00"})
    poor = _project({"MATERIALS": "10.00"})
    occupancy[(rich.pk, "MATERIALS")] = D("0.00")
    assert pr.check_budget(poor.pk, "MATERIALS", D("10.01")).state == "EXCEEDED"


@pytest.mark.django_db
def test_invalid_input_is_rejected(ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    with pytest.raises(DomainError):
        pr.check_budget(project.pk, "WAREHOUSE", D("1.00"))
    with pytest.raises(DomainError):
        pr.check_budget(project.pk, "MATERIALS", D("-0.01"))


@pytest.mark.django_db
def test_overrun_needs_ceo_permission_for_exact_request_and_amount(ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    request_id, other_request = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(DomainError):
        pr.ensure_within_budget(project.pk, "MATERIALS", D("1200.00"), request_id)
    pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("199.99"), reason="срочно",
                       payment_request_id=request_id)  # fmt: skip
    with pytest.raises(DomainError):  # разрешено на 0.01 меньше превышения
        pr.ensure_within_budget(project.pk, "MATERIALS", D("1200.00"), request_id)
    with pytest.raises(DomainError):  # разрешение дано под другую заявку
        pr.ensure_within_budget(project.pk, "MATERIALS", D("1100.00"), other_request)
    with pytest.raises(DomainError):  # по другой статье не действует
        pr.ensure_within_budget(project.pk, "LABOR", D("100.00"), request_id)
    assert pr.ensure_within_budget(project.pk, "MATERIALS", D("1199.99"), request_id).state == "EXCEEDED"
    pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("0.01"), reason="доплата",
                       payment_request_id=request_id)  # fmt: skip
    assert pr.ensure_within_budget(project.pk, "MATERIALS", D("1200.00"), request_id).overrun == D("200.00")


@pytest.mark.django_db
def test_permission_without_request_does_not_open_the_budget(ceo_ctx, occupancy):
    project = _project({"MATERIALS": "1000.00"})
    pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("5000.00"), reason="общее")
    with pytest.raises(DomainError):
        pr.ensure_within_budget(project.pk, "MATERIALS", D("1000.01"), uuid.uuid4())
    with pytest.raises(DomainError):
        pr.ensure_within_budget(project.pk, "MATERIALS", D("1000.01"))


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER", None])
def test_only_ceo_can_permit_overrun_or_touch_budget(role, company, users, occupancy):
    with company_context(company.pk, user_id=users["CEO"].pk, role="CEO"):
        project = _project({"MATERIALS": "1000.00"})
        draft, _ = pr.create_budget(project, [{"budget_item": "MATERIALS", "amount": D("9.00")}], 80)
    actor = users[role].pk if role else None
    with company_context(company.pk, user_id=actor, role=role):
        for action in (
            lambda: pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("1.00"), reason="x"),
            lambda: pr.approve_budget(draft.pk),
            lambda: pr.update_budget(draft, [{"budget_item": "MATERIALS", "amount": D("999999.00")}]),
            lambda: pr.create_project(name="Самовольный"),
        ):
            with pytest.raises(DomainError):
                action()


@pytest.mark.django_db
@pytest.mark.parametrize("amount,reason", [("0.00", "причина"), ("-1.00", "причина"), ("1.00", ""), ("1.00", "   ")])
def test_overrun_permission_requires_reason_and_positive_amount(amount, reason, ceo_ctx):
    project = _project({"MATERIALS": "1000.00"})
    with pytest.raises(DomainError):
        pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D(amount), reason=reason)


@pytest.mark.django_db
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    limit=st.decimals(min_value=0, max_value=10**9, places=2),
    occupied=st.decimals(min_value=0, max_value=10**9, places=2),
    amount=st.decimals(min_value=0, max_value=10**9, places=2),
)
def test_property_exceeded_iff_total_above_limit(limit, occupied, amount, ceo_ctx, occupancy):
    """Свойство: EXCEEDED ⇔ занято + запрошено > лимита; превышение считается точно, без округлений."""
    project = _project({"OTHER": limit})
    occupancy[(project.pk, "OTHER")] = occupied
    check = pr.check_budget(project.pk, "OTHER", amount)
    assert (check.state == "EXCEEDED") == (occupied + amount > limit)
    assert check.overrun == max(occupied + amount - limit, D(0))
    assert check.available == limit - occupied


# ---------- Настоящая параллельность ----------


def _run_threads(n, target):
    results, errors = [], []
    start = threading.Barrier(n)

    def runner(i):
        try:
            start.wait(timeout=10)
            results.append(target(i))
        except Exception as exc:  # noqa: BLE001 — исключение потока передаётся в утверждение теста
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    close_old_connections()
    return results, errors


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_never_exceed_limit(company, users):
    """8 одновременных «утверждений» по 300 при лимите 1000: проходят ровно 3, занятость не превышает лимит.

    Каждый поток — отдельное соединение и транзакция: проверка бюджета, пауза, запись занятости, фиксация.
    """
    ceo = users["CEO"]
    from backend_fixtures import as_owner

    with as_owner(), connection.cursor() as cur:  # служебная таблица теста — DDL владельца, не приложения
        cur.execute("CREATE TABLE IF NOT EXISTS qa_budget_occupancy (project_id uuid, item text, amount numeric(20,2))")
        cur.execute("TRUNCATE qa_budget_occupancy")
        cur.execute("GRANT SELECT, INSERT, DELETE ON qa_budget_occupancy TO fin_app")

    def provider(project_id, item, exclude_request_id=None):
        with connection.cursor() as cur:
            cur.execute("SELECT coalesce(sum(amount), 0) FROM qa_budget_occupancy WHERE project_id = %s AND item = %s",
                        [project_id, item])  # fmt: skip
            return cur.fetchone()[0]

    pr.register_occupancy_provider(provider)
    try:
        with company_context(company.pk, user_id=ceo.pk, role="CEO"):
            project = _project({"MATERIALS": "1000.00"})

        def approve(i):
            with company_context(company.pk, user_id=ceo.pk, role="CEO"), transaction.atomic():
                try:
                    pr.ensure_within_budget(project.pk, "MATERIALS", D("300.00"), uuid.uuid4())
                except DomainError as exc:
                    return exc.code
                time.sleep(0.05)  # окно гонки между проверкой и записью
                with connection.cursor() as cur:
                    cur.execute("INSERT INTO qa_budget_occupancy VALUES (%s, 'MATERIALS', 300)", [project.pk])
                return "approved"

        results, errors = _run_threads(8, approve)
        assert not errors, errors
        with connection.cursor() as cur:
            cur.execute("SELECT coalesce(sum(amount), 0) FROM qa_budget_occupancy")
            total = cur.fetchone()[0]
        assert total <= D("1000.00"), f"лимит превышен при параллельных утверждениях: занято {total}"
        assert sorted(results) == ["approved"] * 3 + ["budget_exceeded"] * 5, results
    finally:
        pr.reset_occupancy_provider()
        with connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS qa_budget_occupancy")


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_overrun_permission_with_same_key_is_recorded_once(company, users, monkeypatch):
    """Одновременные разрешения с одним ключом идемпотентности: одна запись, все вызовы без сбоя.

    Окно гонки между поиском по ключу и вставкой расширено паузой (логика сервиса не меняется),
    чтобы воспроизведение не зависело от загрузки машины.
    """
    from apps.projects.models import BudgetOverrunApproval

    lookup = pr._existing

    def slow_lookup(model, key):
        found = lookup(model, key)
        time.sleep(0.3)
        return found

    monkeypatch.setattr(pr, "_existing", slow_lookup)

    ceo = users["CEO"]
    with company_context(company.pk, user_id=ceo.pk, role="CEO"):
        project = _project({"MATERIALS": "1000.00"})

    def permit(i):
        with company_context(company.pk, user_id=ceo.pk, role="CEO"):
            approval, _ = pr.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("50.00"),
                                             reason="срочно", idempotency_key="same-key")  # fmt: skip
            return approval.pk

    results, errors = _run_threads(6, permit)
    with company_context(company.pk):
        rows = BudgetOverrunApproval.objects.filter(project=project).count()
    assert rows == 1, f"создано записей: {rows}"
    assert not errors, f"повтор с тем же ключом завершился ошибкой вместо возврата первой записи: {errors!r}"
    assert len(set(results)) == 1

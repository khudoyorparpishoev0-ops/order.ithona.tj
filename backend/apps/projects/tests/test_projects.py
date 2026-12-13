import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.audit.models import AuditEvent
from apps.core.api_errors import DomainError
from apps.core.context import company_context
from apps.core.models import CompanySettings
from apps.core.rls import rls_context
from apps.counterparties.models import Customer
from apps.counterparties.tests.test_counterparties import no_default_context
from apps.expenses.models import BudgetItem
from apps.projects import selectors, services
from apps.projects.models import (
    Budget,
    BudgetLine,
    BudgetOverrunApproval,
    Contract,
    ContractStage,
    Project,
)
from conftest import as_owner

pytestmark = pytest.mark.django_db
ROLES = ["CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]
NON_CEO = ROLES[1:]
D = Decimal


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


@pytest.fixture(autouse=True)
def _reset_hooks():
    """Тесты проектов подменяют провайдер занятости; после теста возвращаются зарегистрированные модулями."""
    provider, checks = services._occupancy_provider, list(services._contract_operation_checks)
    services.reset_occupancy_provider()
    services._contract_operation_checks.clear()
    yield
    services.register_occupancy_provider(provider)
    services._contract_operation_checks[:] = checks


@pytest.fixture
def ceo_ctx(company, ceo):
    with company_context(company.pk, ceo.pk, "CEO"):
        yield


def make_project(company, name="Объект «Тест»", status="PLANNED", code=None):
    return Project.unscoped.create(company=company, code=code or f"PRJ-T-{uuid.uuid4().hex[:6]}", name=name,
                                   status=status)


def make_budget(company, project, lines, status="APPROVED", threshold=80, version=1):
    budget = Budget.unscoped.create(company=company, project=project, version=version, status=status,
                                    warn_threshold_pct=threshold)
    for item, amount in lines.items():
        BudgetLine.unscoped.create(company=company, budget=budget, budget_item=item, amount=D(amount))
    return budget


@pytest.fixture
def project(company):
    return make_project(company)


@pytest.fixture
def contract(company, project):
    return Contract.unscoped.create(company=company, project=project, number="Д-1", amount=D("100000.00"))


# ================= права =================

def _ceo_only_calls(project, contract, budget):
    p, c, b = project.pk, contract.pk, budget.pk
    line = [{"budget_item": "MATERIALS", "amount": "10.00"}]
    return [
        ("get", "/api/v1/projects", None),
        ("post", "/api/v1/projects", {"name": "Новый"}),
        ("get", f"/api/v1/projects/{p}", None),
        ("patch", f"/api/v1/projects/{p}", {"name": "Иное"}),
        ("post", f"/api/v1/projects/{p}/activate", {}),
        ("post", f"/api/v1/projects/{p}/suspend", {"reason": "тест"}),
        ("post", f"/api/v1/projects/{p}/resume", {}),
        ("post", f"/api/v1/projects/{p}/complete", {}),
        ("post", f"/api/v1/projects/{p}/cancel", {"reason": "тест"}),
        ("get", f"/api/v1/projects/{p}/contracts", None),
        ("post", f"/api/v1/projects/{p}/contracts", {"number": "Д-2", "amount": "5.00"}),
        ("get", f"/api/v1/contracts/{c}", None),
        ("patch", f"/api/v1/contracts/{c}", {"payment_terms": "x"}),
        ("post", f"/api/v1/contracts/{c}/amendments", {"number": "ДС-1", "new_amount": "7.00"}),
        ("post", f"/api/v1/contracts/{c}/stages",
         {"name": "Аванс", "stage_type": "ADVANCE", "amount": "1.00", "due_condition": "AFTER_SIGNING", "due_days": 3}),
        ("get", f"/api/v1/projects/{p}/budgets", None),
        ("post", f"/api/v1/projects/{p}/budgets", {"lines": line}),
        ("get", f"/api/v1/budgets/{b}", None),
        ("patch", f"/api/v1/budgets/{b}", {"lines": line}),
        ("post", f"/api/v1/budgets/{b}/approve", {}),
        ("get", f"/api/v1/projects/{p}/budget-status", None),
        ("get", f"/api/v1/projects/{p}/budget-overruns", None),
        ("post", f"/api/v1/projects/{p}/budget-overruns",
         {"budget_item": "MATERIALS", "amount": "1.00", "reason": "тест"}),
    ]


@pytest.mark.parametrize("role", NON_CEO)
def test_everything_but_lookup_is_404_for_non_ceo(api_client_for, company, project, contract, role):
    budget = make_budget(company, project, {"MATERIALS": "100.00"}, status="DRAFT")
    client = api_client_for(role)
    for method, url, body in _ceo_only_calls(project, contract, budget):
        kwargs = {"format": "json", **idem()} if body is not None else {}
        resp = getattr(client, method)(url, body, **kwargs) if body is not None else client.get(url)
        assert resp.status_code == 404, (role, method, url, resp.status_code)
    # ничего не изменилось
    assert Project.unscoped.count() == 1 and Project.unscoped.get().status == "PLANNED"
    assert Contract.unscoped.count() == 1 and ContractStage.unscoped.count() == 0
    assert Budget.unscoped.get().status == "DRAFT" and BudgetOverrunApproval.unscoped.count() == 0


def test_ceo_can_reach_every_endpoint(api_client_for, company, project, contract):
    budget = make_budget(company, project, {"MATERIALS": "100.00"}, status="DRAFT")
    client = api_client_for("CEO")
    for method, url, body in _ceo_only_calls(project, contract, budget):
        kwargs = {"format": "json", **idem()} if body is not None else {}
        resp = getattr(client, method)(url, body, **kwargs) if body is not None else client.get(url)
        assert resp.status_code not in (401, 403, 404, 405, 500), (method, url, resp.status_code, resp.content)


@pytest.mark.parametrize("role", ROLES)
def test_lookup_for_all_roles_has_no_financial_fields(api_client_for, company, project, contract, role):
    make_budget(company, project, {"MATERIALS": "100.00"})
    make_project(company, "Завершённый", status="COMPLETED")
    make_project(company, "Отменённый", status="CANCELLED")
    make_project(company, "Приостановленный", status="SUSPENDED")
    active = make_project(company, "Активный", status="ACTIVE")
    resp = api_client_for(role).get("/api/v1/projects/lookup")
    assert resp.status_code == 200
    rows = resp.json()["results"]
    assert all(set(r) == {"id", "name"} for r in rows)
    assert {r["id"] for r in rows} == {str(project.pk), str(active.pk)}
    assert "100.00" not in resp.content.decode() and "amount" not in resp.content.decode()


def test_anonymous_and_no_mfa_rejected(anon_client, api_client_for, project):
    for url in ("/api/v1/projects", "/api/v1/projects/lookup", f"/api/v1/projects/{project.pk}"):
        assert anon_client.get(url).status_code in (401, 403)
        assert api_client_for("CEO", mfa_ok=False).get(url).status_code in (401, 403)


# ================= проекты и статусы =================

def test_create_project_idempotent_with_code_and_audit(api_client_for, company):
    customer = Customer.unscoped.create(company=company, name="ООО «Тест-Заказчик»")
    client = api_client_for("CEO")
    body = {"name": "Видеонаблюдение, тестовый объект", "customer": str(customer.pk)}
    assert client.post("/api/v1/projects", body, format="json").status_code == 400  # нет Idempotency-Key
    key = idem()
    first = client.post("/api/v1/projects", body, format="json", **key)
    second = client.post("/api/v1/projects", body, format="json", **key)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"] and first.json()["status"] == "PLANNED"
    assert first.json()["code"].startswith("PRJ-") and first.json()["code"].endswith("-0001")
    assert first.json()["customer"] == str(customer.pk)
    third = client.post("/api/v1/projects", {"name": "Второй"}, format="json", **idem())
    assert third.json()["code"].endswith("-0002")
    assert Project.unscoped.count() == 2
    assert AuditEvent.objects.filter(action="project.created").count() == 2


def test_create_project_with_foreign_customer_rejected(api_client_for, other_company):
    with as_owner():
        foreign = Customer.unscoped.create(company=other_company, name="Чужой заказчик")
    resp = api_client_for("CEO").post("/api/v1/projects", {"name": "X", "customer": str(foreign.pk)}, format="json",
                                      **idem())
    assert resp.status_code in (400, 422) and Project.unscoped.count() == 0


def test_status_lifecycle(api_client_for, project):
    client = api_client_for("CEO")

    def cmd(name, body=None):
        return client.post(f"/api/v1/projects/{project.pk}/{name}", body or {}, format="json", **idem())

    assert cmd("activate").json()["status"] == "ACTIVE"
    assert cmd("activate").status_code == 200  # повтор команды безопасен
    assert cmd("suspend").status_code == 422  # причина обязательна
    assert cmd("suspend", {"reason": "нет финансирования"}).json()["status"] == "SUSPENDED"
    assert cmd("complete").status_code == 409  # из SUSPENDED завершить нельзя
    assert cmd("resume").json()["status"] == "ACTIVE"
    assert cmd("resume").status_code == 409  # уже не приостановлен
    assert cmd("complete").json()["status"] == "COMPLETED"
    for name in ("activate", "suspend", "resume"):
        assert cmd(name, {"reason": "x"}).status_code == 409
    assert cmd("cancel", {"reason": "x"}).status_code == 409  # завершённый не отменяется
    assert Project.unscoped.get(pk=project.pk).status == "COMPLETED"
    actions = list(AuditEvent.objects.filter(action__startswith="project.").values_list("action", flat=True))
    assert sorted(actions) == ["project.activate", "project.complete", "project.resume", "project.suspend"]


@pytest.mark.parametrize("start", ["PLANNED", "ACTIVE", "SUSPENDED"])
def test_cancel_from_open_statuses_requires_reason(api_client_for, company, start):
    project = make_project(company, status=start)
    client = api_client_for("CEO")
    url = f"/api/v1/projects/{project.pk}/cancel"
    assert client.post(url, {}, format="json", **idem()).status_code == 422
    resp = client.post(url, {"reason": "заказчик отказался"}, format="json", **idem())
    assert resp.status_code == 200 and resp.json()["status"] == "CANCELLED"
    assert resp.json()["status_reason"] == "заказчик отказался"
    assert client.post(f"/api/v1/projects/{project.pk}/activate", {}, format="json", **idem()).status_code == 409


def test_command_requires_idempotency_key(api_client_for, project):
    resp = api_client_for("CEO").post(f"/api/v1/projects/{project.pk}/activate", {}, format="json")
    assert resp.status_code == 400 and Project.unscoped.get().status == "PLANNED"


def test_services_refuse_non_ceo(company, project, users):
    with company_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        for call in (
            lambda: services.create_project(name="x"),
            lambda: services.change_status(project.pk, "activate"),
            lambda: services.create_budget(project, []),
            lambda: services.approve_budget(uuid.uuid4()),
            lambda: services.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("1"),
                                             reason="x"),
        ):
            with pytest.raises(DomainError) as err:
                call()
            assert err.value.code == "not_found" and err.value.status_code == 404


# ================= договоры =================

def test_contract_patch_until_first_operation(api_client_for, project):
    client = api_client_for("CEO")
    created = client.post(f"/api/v1/projects/{project.pk}/contracts",
                          {"number": "Д-10", "amount": "50000.00", "currency": "USD", "signed_on": "2027-01-10"},
                          format="json", **idem())
    assert created.status_code == 201 and created.json()["currency"] == "USD"
    cid = created.json()["id"]
    dup = client.post(f"/api/v1/projects/{project.pk}/contracts", {"number": "Д-10", "amount": "1.00"},
                      format="json", **idem())
    assert dup.status_code == 409
    ok = client.patch(f"/api/v1/contracts/{cid}", {"amount": "60000.00"}, format="json")
    assert ok.status_code == 200 and ok.json()["amount"] == "60000.00"
    # хук модуля receivables: по договору появилась операция
    services.register_contract_operations_check(lambda contract_id: str(contract_id) == cid)
    blocked = client.patch(f"/api/v1/contracts/{cid}", {"amount": "1.00"}, format="json")
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "contract_has_operations"
    assert Contract.unscoped.get(pk=cid).amount == D("60000.00")
    amend = client.post(f"/api/v1/contracts/{cid}/amendments", {"number": "ДС-1", "new_amount": "75000.00"},
                        format="json", **idem())
    assert amend.status_code == 201
    detail = client.get(f"/api/v1/contracts/{cid}").json()
    assert detail["amount"] == "60000.00" and detail["effective_amount"] == "75000.00"
    assert len(detail["amendments"]) == 1


def test_contract_with_amendment_is_not_patchable(api_client_for, contract):
    client = api_client_for("CEO")
    client.post(f"/api/v1/contracts/{contract.pk}/amendments", {"number": "ДС-1", "new_amount": "120000.00"},
                format="json", **idem())
    assert client.patch(f"/api/v1/contracts/{contract.pk}", {"amount": "1.00"}, format="json").status_code == 409


def test_contract_amount_must_be_positive(api_client_for, project):
    resp = api_client_for("CEO").post(f"/api/v1/projects/{project.pk}/contracts", {"number": "Д-0", "amount": "0"},
                                      format="json", **idem())
    assert resp.status_code >= 400 and Contract.unscoped.count() == 0


def test_stages(api_client_for, contract):
    client = api_client_for("CEO")
    url = f"/api/v1/contracts/{contract.pk}/stages"
    advance = {"name": "Аванс 60%", "stage_type": "ADVANCE", "amount": "60000.00", "due_condition": "AFTER_SIGNING",
               "due_days": 5}
    key = idem()
    assert client.post(url, advance, format="json", **key).status_code == 201
    assert client.post(url, advance, format="json", **key).status_code == 200  # повтор
    no_date = {"name": "Этап", "stage_type": "MILESTONE", "amount": "10000.00", "due_condition": "FIXED_DATE"}
    assert client.post(url, no_date, format="json", **idem()).status_code == 422
    no_days = {"name": "Этап", "stage_type": "MILESTONE", "amount": "10000.00", "due_condition": "AFTER_ACCEPTANCE"}
    assert client.post(url, no_days, format="json", **idem()).status_code == 422
    too_much = {"name": "Финал", "stage_type": "FINAL", "amount": "40000.01", "due_condition": "AFTER_ACCEPTANCE",
                "due_days": 10}
    resp = client.post(url, too_much, format="json", **idem())
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "stages_exceed_contract"
    final = {**too_much, "amount": "40000.00"}
    assert client.post(url, final, format="json", **idem()).status_code == 201
    stages = client.get(f"/api/v1/contracts/{contract.pk}").json()["stages"]
    assert [(s["position"], s["stage_type"], s["amount"]) for s in stages] == [
        (1, "ADVANCE", "60000.00"), (2, "FINAL", "40000.00")]


def test_stage_due_date(company, contract):
    import datetime as dt
    contract.signed_on = dt.date(2027, 1, 10)
    mk = lambda **kw: ContractStage(company=company, contract=contract, name="x", stage_type="MILESTONE",  # noqa: E731
                                    amount=D("1"), **kw)
    assert services.stage_due_date(mk(due_condition="FIXED_DATE", due_date=dt.date(2027, 3, 1))) == dt.date(2027, 3, 1)
    assert services.stage_due_date(mk(due_condition="AFTER_SIGNING", due_days=5)) == dt.date(2027, 1, 15)
    after = mk(due_condition="AFTER_ACCEPTANCE", due_days=10)
    assert services.stage_due_date(after) is None  # приёмки ещё не было — срок не наступил
    assert services.stage_due_date(after, accepted_on=dt.date(2027, 2, 1)) == dt.date(2027, 2, 11)


# ================= версии бюджета =================

def test_budget_versions(api_client_for, company, project):
    CompanySettings.unscoped.filter(company=company).update(budget_warn_threshold_pct=70)
    client = api_client_for("CEO")
    url = f"/api/v1/projects/{project.pk}/budgets"
    lines = [{"budget_item": "MATERIALS", "amount": "1000.00"}, {"budget_item": "LABOR", "amount": "500.00"}]
    v1 = client.post(url, {"lines": lines}, format="json", **idem())
    assert v1.status_code == 201
    b1 = v1.json()
    assert (b1["version"], b1["status"], b1["warn_threshold_pct"], b1["total"]) == (1, "DRAFT", 70, "1500.00")
    assert client.post(url, {"lines": lines}, format="json", **idem()).status_code == 409  # второй черновик
    patched = client.patch(f"/api/v1/budgets/{b1['id']}",
                           {"lines": [{"budget_item": "MATERIALS", "amount": "2000.00"}], "warn_threshold_pct": 90},
                           format="json")
    assert patched.status_code == 200 and patched.json()["total"] == "2000.00"
    assert patched.json()["warn_threshold_pct"] == 90
    key = idem()
    assert client.post(f"/api/v1/budgets/{b1['id']}/approve", {}, format="json", **key).json()["status"] == "APPROVED"
    assert client.post(f"/api/v1/budgets/{b1['id']}/approve", {}, format="json", **key).status_code == 200
    assert client.patch(f"/api/v1/budgets/{b1['id']}", {"lines": lines}, format="json").status_code == 409
    v2 = client.post(url, {"lines": lines, "warn_threshold_pct": 85}, format="json", **idem()).json()
    assert v2["version"] == 2
    with company_context(company.pk):
        assert selectors.budget_limits(project.pk) == {"MATERIALS": D("2000.00")}  # действует v1, пока v2 черновик
    assert client.post(f"/api/v1/budgets/{v2['id']}/approve", {}, format="json", **idem()).status_code == 200
    statuses = dict(Budget.unscoped.filter(project=project).values_list("version", "status"))
    assert statuses == {1: "SUPERSEDED", 2: "APPROVED"}
    assert client.post(f"/api/v1/budgets/{b1['id']}/approve", {}, format="json", **idem()).status_code == 409
    with company_context(company.pk):
        assert selectors.budget_limits(project.pk) == {"MATERIALS": D("1000.00"), "LABOR": D("500.00")}
    assert AuditEvent.objects.filter(action="budget.approved").count() == 2


def test_budget_validation(api_client_for, project):
    client = api_client_for("CEO")
    url = f"/api/v1/projects/{project.pk}/budgets"
    dup = [{"budget_item": "LABOR", "amount": "1.00"}, {"budget_item": "LABOR", "amount": "2.00"}]
    assert client.post(url, {"lines": dup}, format="json", **idem()).status_code == 422
    assert client.post(url, {"lines": [{"budget_item": "WAREHOUSE", "amount": "1.00"}]}, format="json",
                       **idem()).status_code in (400, 422)
    assert client.post(url, {"lines": [{"budget_item": "LABOR", "amount": "-1.00"}]}, format="json",
                       **idem()).status_code in (400, 422)
    assert client.post(url, {"lines": [], "warn_threshold_pct": 101}, format="json", **idem()).status_code in (400, 422)
    empty = client.post(url, {"lines": []}, format="json", **idem())
    assert empty.status_code == 201
    resp = client.post(f"/api/v1/budgets/{empty.json()['id']}/approve", {}, format="json", **idem())
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "budget_empty"


def test_all_canon_budget_items_accepted(api_client_for, project):
    lines = [{"budget_item": item, "amount": "100.00"} for item in BudgetItem.values]
    assert len(lines) == 10 and "LABOR" in BudgetItem.values
    resp = api_client_for("CEO").post(f"/api/v1/projects/{project.pk}/budgets", {"lines": lines}, format="json",
                                      **idem())
    assert resp.status_code == 201 and resp.json()["total"] == "1000.00"


def test_one_approved_budget_per_project_db_constraint(company, project):
    make_budget(company, project, {"LABOR": "1.00"}, version=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        make_budget(company, project, {"LABOR": "1.00"}, version=2)


# ================= бюджетный контроль =================

def provider(value, calls=None):
    def fn(project_id, budget_item, exclude_request_id=None):
        if calls is not None:
            calls.append((project_id, budget_item, exclude_request_id))
        return D(value)
    return fn


@pytest.mark.parametrize("occupied,amount,state", [
    ("0.00", "0.00", "OK"),
    ("0.00", "799.99", "OK"),
    ("0.00", "800.00", "WARN"),       # ровно порог 80 %
    ("500.00", "299.99", "OK"),
    ("500.00", "300.00", "WARN"),
    ("500.00", "500.00", "WARN"),     # ровно лимит — ещё не превышение
    ("500.00", "500.01", "EXCEEDED"),
    ("1000.00", "0.00", "WARN"),
    ("1000.01", "0.00", "EXCEEDED"),
    ("0.00", "1000.01", "EXCEEDED"),
])
def test_check_budget_states(company, project, ceo_ctx, occupied, amount, state):
    make_budget(company, project, {"MATERIALS": "1000.00"}, threshold=80)
    services.register_occupancy_provider(provider(occupied))
    check = services.check_budget(project.pk, "MATERIALS", D(amount))
    assert check.state == state
    assert (check.limit, check.occupied, check.available) == (D("1000.00"), D(occupied), D("1000.00") - D(occupied))
    assert check.overrun == max(D(occupied) + D(amount) - D("1000.00"), D("0"))
    assert check.has_budget is True and check.warn_threshold_pct == 80


@pytest.mark.parametrize("threshold,amount,state", [(50, "499.99", "OK"), (50, "500.00", "WARN"),
                                                    (100, "999.99", "OK"), (100, "1000.00", "WARN"),
                                                    (1, "9.99", "OK"), (1, "10.00", "WARN")])
def test_check_budget_configurable_threshold(company, project, ceo_ctx, threshold, amount, state):
    make_budget(company, project, {"MATERIALS": "1000.00"}, threshold=threshold)
    assert services.check_budget(project.pk, "MATERIALS", D(amount)).state == state


def test_check_budget_default_provider_is_zero_and_passes_exclude(company, project, ceo_ctx):
    make_budget(company, project, {"MATERIALS": "1000.00"})
    assert services.check_budget(project.pk, "MATERIALS", D("100.00")).occupied == D("0.00")
    calls, req = [], uuid.uuid4()
    services.register_occupancy_provider(provider("10.00", calls))
    services.check_budget(project.pk, "MATERIALS", D("1.00"), exclude_request_id=req)
    assert calls == [(project.pk, "MATERIALS", req)]


def test_check_budget_without_budget_or_line_is_strict(company, project, ceo_ctx):
    none = services.check_budget(project.pk, "MATERIALS", D("0.01"))
    assert (none.state, none.limit, none.has_budget) == ("EXCEEDED", D("0.00"), False)
    assert services.check_budget(project.pk, "MATERIALS", D("0.00")).state == "OK"
    make_budget(company, project, {"MATERIALS": "1000.00"})
    other_item = services.check_budget(project.pk, "TRANSPORT", D("1.00"))
    assert (other_item.state, other_item.has_budget) == ("EXCEEDED", False)


def test_check_budget_ignores_draft_and_superseded(company, project, ceo_ctx):
    make_budget(company, project, {"MATERIALS": "9999.00"}, status="SUPERSEDED", version=1)
    make_budget(company, project, {"MATERIALS": "100.00"}, status="APPROVED", version=2)
    make_budget(company, project, {"MATERIALS": "5000.00"}, status="DRAFT", version=3)
    assert services.check_budget(project.pk, "MATERIALS", D("0")).limit == D("100.00")


def test_check_budget_rejects_bad_input(company, project, ceo_ctx):
    with pytest.raises(DomainError):
        services.check_budget(project.pk, "WAREHOUSE", D("1"))
    with pytest.raises(DomainError):
        services.check_budget(project.pk, "MATERIALS", D("-1"))


def test_check_budget_uses_decimal_not_float(company, project, ceo_ctx):
    make_budget(company, project, {"MATERIALS": "0.30"}, threshold=100)
    services.register_occupancy_provider(provider("0.10"))
    check = services.check_budget(project.pk, "MATERIALS", D("0.20"))  # 0.1 + 0.2 во float дало бы превышение
    assert check.state == "WARN" and check.overrun == D("0.00")
    assert all(isinstance(v, D) for v in (check.limit, check.occupied, check.available, check.overrun))


# ================= превышение бюджета =================

def test_overrun_requires_ceo_permission(company, project, ceo, ceo_ctx):
    make_budget(company, project, {"MATERIALS": "1000.00"})
    services.register_occupancy_provider(provider("900.00"))
    req = uuid.uuid4()
    assert services.ensure_within_budget(project.pk, "MATERIALS", D("100.00"), req).state == "WARN"
    with pytest.raises(DomainError) as err:
        services.ensure_within_budget(project.pk, "MATERIALS", D("250.00"), req)
    assert err.value.code == "budget_exceeded"
    with pytest.raises(DomainError) as err:
        services.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("150.00"), reason="  ",
                                 payment_request_id=req)
    assert err.value.code == "reason_required"
    # разрешение меньше превышения — недостаточно
    services.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("100.00"),
                             reason="срочная закупка", payment_request_id=req)
    with pytest.raises(DomainError):
        services.ensure_within_budget(project.pk, "MATERIALS", D("250.00"), req)
    services.approve_overrun(project_id=project.pk, budget_item="MATERIALS", amount=D("50.00"),
                             reason="доплата", payment_request_id=req)
    check = services.ensure_within_budget(project.pk, "MATERIALS", D("250.00"), req)
    assert check.state == "EXCEEDED" and check.overrun == D("150.00")
    # разрешение привязано к заявке и статье
    with pytest.raises(DomainError):
        services.ensure_within_budget(project.pk, "MATERIALS", D("250.00"), uuid.uuid4())
    with pytest.raises(DomainError):
        services.ensure_within_budget(project.pk, "TRANSPORT", D("250.00"), req)
    events = AuditEvent.objects.filter(action="budget.overrun_approved")
    assert events.count() == 2
    assert BudgetOverrunApproval.unscoped.filter(approved_by=ceo).count() == 2


def test_overrun_api(api_client_for, company, project):
    client = api_client_for("CEO")
    url = f"/api/v1/projects/{project.pk}/budget-overruns"
    req = str(uuid.uuid4())
    body = {"budget_item": "LABOR", "amount": "300.00", "reason": "доп. смена", "payment_request_id": req}
    assert client.post(url, {**body, "reason": ""}, format="json", **idem()).status_code == 422
    assert client.post(url, {**body, "amount": "0"}, format="json", **idem()).status_code == 422
    assert client.post(url, body, format="json").status_code == 400
    key = idem()
    assert client.post(url, body, format="json", **key).status_code == 201
    assert client.post(url, body, format="json", **key).status_code == 200
    rows = client.get(url).json()["results"]
    assert len(rows) == 1 and rows[0]["amount"] == "300.00" and rows[0]["payment_request_id"] == req


def test_overrun_approval_is_immutable(company, project, ceo, ceo_ctx):
    approval, _ = services.approve_overrun(project_id=project.pk, budget_item="LABOR", amount=D("10.00"), reason="x")
    with pytest.raises(DatabaseError), transaction.atomic():
        BudgetOverrunApproval.unscoped.filter(pk=approval.pk).update(amount=D("99999.00"))
    with pytest.raises(DatabaseError), transaction.atomic():
        BudgetOverrunApproval.unscoped.filter(pk=approval.pk).delete()
    assert BudgetOverrunApproval.unscoped.get(pk=approval.pk).amount == D("10.00")


def test_budget_status_endpoint(api_client_for, company, project):
    budget = make_budget(company, project, {"MATERIALS": "1000.00", "LABOR": "400.00"}, threshold=80)
    services.register_occupancy_provider(
        lambda project_id, item, exclude_request_id=None: {"MATERIALS": D("850.00"), "TRANSPORT": D("5.00")}.get(
            item, D("0.00")))
    data = api_client_for("CEO").get(f"/api/v1/projects/{project.pk}/budget-status").json()
    assert data["budget_id"] == str(budget.pk) and data["warn_threshold_pct"] == 80
    by_item = {i["budget_item"]: i for i in data["items"]}
    assert set(by_item) == {"MATERIALS", "LABOR", "TRANSPORT"}
    assert by_item["MATERIALS"] == {"budget_item": "MATERIALS", "limit": "1000.00", "occupied": "850.00",
                                    "available": "150.00", "state": "WARN"}
    assert by_item["LABOR"]["state"] == "OK"
    assert by_item["TRANSPORT"]["state"] == "EXCEEDED"  # расход по статье без лимита


# ================= изоляция компаний и RLS =================

def test_other_company_isolation(api_client_for, company, project, other_company, other_ceo):
    with as_owner():
        foreign = make_project(other_company, "Чужой объект")
        f_contract = Contract.unscoped.create(company=other_company, project=foreign, number="Ч-1", amount=D("5.00"))
        f_budget = make_budget(other_company, foreign, {"MATERIALS": "777.00"}, status="DRAFT")
    client = api_client_for("CEO")
    assert [r["id"] for r in client.get("/api/v1/projects").json()["results"]] == [str(project.pk)]
    assert [r["id"] for r in client.get("/api/v1/projects/lookup").json()["results"]] == [str(project.pk)]
    for method, url, body in _ceo_only_calls(foreign, f_contract, f_budget):
        if url == "/api/v1/projects":
            continue
        kwargs = {"format": "json", **idem()} if body is not None else {}
        resp = getattr(client, method)(url, body, **kwargs) if body is not None else client.get(url)
        assert resp.status_code == 404, (method, url, resp.status_code)
    with as_owner():
        assert Project.unscoped.get(pk=foreign.pk).status == "PLANNED"
        assert Budget.unscoped.get(pk=f_budget.pk).status == "DRAFT"
        assert BudgetOverrunApproval.unscoped.count() == 0
    with company_context(company.pk, role="CEO"):
        assert services.check_budget(foreign.pk, "MATERIALS", D("1.00")).limit == D("0.00")
    other = api_client_for(other_ceo)
    assert [r["id"] for r in other.get("/api/v1/projects").json()["results"]] == [str(foreign.pk)]
    # нумерация проектов у каждой компании своя
    assert other.post("/api/v1/projects", {"name": "Y"}, format="json", **idem()).json()["code"].endswith("-0001")


def test_rls_under_app_role(company, project, other_company):
    with as_owner():
        foreign = make_project(other_company, "Чужой объект")
        Contract.unscoped.create(company=other_company, project=foreign, number="Ч-1", amount=D("5.00"))
        make_budget(other_company, foreign, {"MATERIALS": "777.00"})
    make_budget(company, project, {"MATERIALS": "100.00"})
    with rls_context(company.pk, role="REQUESTER"):
        assert list(Project.unscoped.values_list("pk", flat=True)) == [project.pk]
        assert Contract.unscoped.count() == 0
        assert list(Budget.unscoped.values_list("project_id", flat=True)) == [project.pk]
        assert list(BudgetLine.unscoped.values_list("amount", flat=True)) == [D("100.00")]
        with pytest.raises(DatabaseError), transaction.atomic():
            Project.unscoped.bulk_create([Project(company=other_company, code="HACK", name="x")])
        assert BudgetLine.unscoped.filter(company=other_company).update(amount=D("1.00")) == 0
    with as_owner():
        assert BudgetLine.unscoped.get(company=other_company).amount == D("777.00")
    with no_default_context(), rls_context(None):
        assert Project.unscoped.count() == 0 and Budget.unscoped.count() == 0


def test_d07_late_replay_of_status_command_does_not_change_state(api_client_for, project):
    """D-07: запоздалый повтор первой команды с тем же ключом возвращает сохранённый ответ и состояние не меняет."""
    client = api_client_for("CEO")
    url = f"/api/v1/projects/{project.pk}"
    assert client.post(f"{url}/activate", {}, format="json", **idem()).status_code == 200
    first_key = idem()
    first = client.post(f"{url}/suspend", {"reason": "пауза"}, format="json", **first_key)
    assert first.json()["status"] == "SUSPENDED"
    assert client.post(f"{url}/resume", {}, format="json", **idem()).json()["status"] == "ACTIVE"
    late = client.post(f"{url}/suspend", {"reason": "пауза"}, format="json", **first_key)
    assert late.status_code == 200 and late["Idempotent-Replay"] == "true"
    assert Project.unscoped.get(pk=project.pk).status == "ACTIVE"
    assert AuditEvent.objects.filter(action="project.suspend").count() == 1
    reused = client.post(f"{url}/suspend", {"reason": "другая причина"}, format="json", **first_key)
    assert reused.status_code == 409 and reused.json()["error"]["code"] == "idempotency_key_reused"


def test_d07_budget_approve_replay_is_stored(api_client_for, project):
    """Утверждение бюджета тоже хранит ключ: `BudgetApproveView` обёрнут `@idempotent`."""
    from apps.projects.api.views import BudgetApproveView, ProjectCommandView
    assert getattr(BudgetApproveView.post, "__wrapped__", None) is not None
    assert getattr(ProjectCommandView.post, "__wrapped__", None) is not None

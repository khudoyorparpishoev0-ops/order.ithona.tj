"""Независимая приёмка конфиденциальности модулей AGENT-03: counterparties, expenses, projects.

Проверяется поведение, а не код: что видит роль, которой ресурс закрыт, и что видит чужая компания.
"""

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.core.context import company_context
from apps.core.rls import rls_context

from .rbac_matrix import ALLOW, MATRIX, PUBLIC, ROLES, access_for
from .test_rls_guard import _rls_state, company_tables
from .urlwalk import api_routes
from .world import NOBODY, build_world, call, path_for

NEW_TABLES = [
    "counterparties_customer",
    "counterparties_supplier",
    "expenses_category",
    "expenses_required_document_rule",
    "projects_project",
    "projects_contract",
    "projects_contract_amendment",
    "projects_contract_stage",
    "projects_budget",
    "projects_budget_line",
    "projects_budget_overrun_approval",
]
# Слова, которых не должно быть в ответах ролям без права на финансовые данные проекта/контрагента.
FINANCIAL_KEYS = {
    "amount", "effective_amount", "limit", "occupied", "available", "total", "budget", "contract", "customer",
    "tax_id", "phone", "email", "address", "payment_terms", "payment_terms_days", "notes", "contact_person",
    "status", "code", "count",
}  # fmt: skip

ROUTES = {(r.name, m.upper()): r for r in api_routes() for m in r.methods}
# Только маршруты модулей AGENT-03 (их ключи — шаблоны путей); казначейство — в test_confidentiality_treasury.py
_NEW_KEYS = ("path", "body_for", "multipart", "empty", "empty_finding", "deviation")


def _plain(v):
    """Строки матрицы справочников и проектов; заявки/подотчёт/документы проверяются в test_rbac_matrix и acceptance."""
    return (v.get("world") in (None, "a03") and v.get("access") and not callable(v.get("body"))
            and not any(k in v for k in _NEW_KEYS))  # fmt: skip


A03 = {k: v for k, v in MATRIX.items() if k[0].startswith("api/v1/") and _plain(v)}
ID_KEYS = sorted(k for k in A03 if "obj" in A03[k])
NON_CEO = [r for r in ROLES if r != "CEO"]


@pytest.mark.django_db
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("path", ["/api/v1/suppliers/lookup", "/api/v1/projects/lookup"])
def test_lookup_returns_only_id_and_name(role, path, api_client_for, users, company):
    build_world(company, users["CEO"])
    resp = api_client_for(role).get(path)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"results"}, f"лишние поля верхнего уровня (счётчики/метаданные): {set(body)}"
    assert body["results"], "краткий список пуст — проверка бессодержательна"
    for row in body["results"]:
        assert set(row) == {"id", "name"}, f"{role}: в кратком списке лишние поля {set(row) - {'id', 'name'}}"
    assert not (FINANCIAL_KEYS & {k for row in body["results"] for k in row})


@pytest.mark.django_db
def test_lookup_text_does_not_leak_amounts_or_requisites(api_client_for, users, company):
    """В сыром теле ответа нет ни сумм договора/бюджета, ни реквизитов поставщика, ни названия заказчика."""
    build_world(company, users["CEO"])
    for path in ("/api/v1/suppliers/lookup", "/api/v1/projects/lookup"):
        raw = api_client_for("REQUESTER").get(path).content.decode()
        for secret in (
            "10000",
            "1000.00",
            "500.00",
            "010099887",
            "020011223",
            "+992900000001",
            "Заказчик-QA",
            "Д-QA-1",
        ):
            assert secret not in raw, f"{path}: утечка «{secret}»"


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_closed_object_is_indistinguishable_from_missing(role, api_client_for, users, company):
    """Закрытый ресурс и несуществующий id дают одинаковые статус и тело — существование не раскрывается."""
    world = build_world(company, users["CEO"])
    client = api_client_for(role)
    checked = 0
    for key in ID_KEYS:
        entry, route = MATRIX[key], ROUTES[key]
        if access_for(entry, role) == ALLOW:
            continue
        real = call(client, key[1], path_for(route, entry, world), entry.get("body"))
        ghost = call(client, key[1], path_for(route, entry, pk=NOBODY), entry.get("body"))
        assert real.status_code == ghost.status_code == 404, f"{key}: {real.status_code} / {ghost.status_code}"
        assert real.content == ghost.content, f"{key}: тело ответа различает закрытый и несуществующий объект"
        for secret in ("Объект QA", "Заказчик-QA", "Поставщик-QA", "Д-QA-1", "1000.00"):
            assert secret not in real.content.decode(), f"{key}: в отказе есть «{secret}»"
        checked += 1
    assert checked >= 20


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_closed_collections_answer_like_unknown_route_family(role, api_client_for, users, company):
    """Закрытые списки и создание: 404 без данных, тело не зависит от того, есть ли объекты."""
    client = api_client_for(role)
    before = {}
    keys = [k for k in sorted(A03) if "obj" not in MATRIX[k] and MATRIX[k]["access"] != PUBLIC
            and access_for(MATRIX[k], role) != ALLOW and not k[0].startswith("auth-")]  # fmt: skip
    for key in keys:
        before[key] = call(client, key[1], ROUTES[key].path, MATRIX[key].get("body"))
        assert before[key].status_code == 404, f"{key}: {before[key].status_code}"
    build_world(company, users["CEO"])
    for key in keys:
        after = call(client, key[1], ROUTES[key].path, MATRIX[key].get("body"))
        assert (after.status_code, after.content) == (404, before[key].content), key
    assert keys


@pytest.mark.django_db
def test_denied_writes_change_nothing(api_client_for, users, company):
    """Отказ — не только код ответа: объект действительно не изменён и ничего не создано."""
    from apps.counterparties.models import Customer, Supplier
    from apps.projects.models import Budget, BudgetOverrunApproval, Contract, ContractAmendment, ContractStage, Project

    world = build_world(company, users["CEO"])
    models = [Customer, Supplier, Project, Contract, ContractAmendment, ContractStage, Budget, BudgetOverrunApproval]

    def snapshot():
        with company_context(company.pk):
            return [sorted(map(str, m.objects.values_list())) for m in models]

    before = snapshot()
    for role in ("CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        client = api_client_for(role)
        for key in sorted(A03):
            entry = MATRIX[key]
            if key[1] == "GET" or key[0].startswith("auth-") or access_for(entry, role) == ALLOW:
                continue
            call(client, key[1], path_for(ROUTES[key], entry, world), entry.get("body"))
    assert snapshot() == before


@pytest.mark.django_db
def test_accountant_cannot_change_supplier_but_can_read_and_create(api_client_for, users, company):
    world = build_world(company, users["CEO"])
    client = api_client_for("ACCOUNTANT")
    path = f"/api/v1/suppliers/{world['supplier'].pk}"
    assert client.get(path).status_code == 200
    assert call(client, "PATCH", path, {"name": "Подмена"}).status_code == 404
    world["supplier"].refresh_from_db()
    assert world["supplier"].name == "ООО «Поставщик-QA»"
    assert call(client, "POST", "/api/v1/suppliers", {"name": "ИП Новый"}).status_code == 201


@pytest.mark.django_db
def test_second_company_cannot_reach_any_object_by_id(api_client_for, users, company, other_company, other_ceo):
    """CEO чужой компании: каждый маршрут с id отвечает как на несуществующий объект и ничего не меняет."""
    world = build_world(company, users["CEO"])
    foreign = api_client_for(other_ceo)
    for key in ID_KEYS:
        entry, route = MATRIX[key], ROUTES[key]
        real = call(foreign, key[1], path_for(route, entry, world), entry.get("body"))
        ghost = call(foreign, key[1], path_for(route, entry, pk=NOBODY), entry.get("body"))
        assert real.status_code == 404, f"{key}: чужая компания получила {real.status_code} {real.content[:200]}"
        assert real.content == ghost.content, key
    world["supplier"].refresh_from_db()
    world["project"].refresh_from_db()
    world["budget_draft"].refresh_from_db()
    assert world["supplier"].phone == "+992900000001"
    assert world["project"].status == "ACTIVE" and world["budget_draft"].status == "DRAFT"


@pytest.mark.django_db
def test_second_company_lists_are_empty_of_our_data(api_client_for, users, company, other_company, other_ceo):
    build_world(company, users["CEO"])
    foreign = api_client_for(other_ceo)
    for path in ("suppliers", "suppliers/lookup", "customers", "projects", "projects/lookup", "expense-categories"):
        resp = foreign.get(f"/api/v1/{path}")
        assert resp.status_code == 200, path
        raw = resp.content.decode()
        assert "QA" not in raw, f"{path}: чужая компания видит наши данные: {raw[:200]}"


@pytest.mark.django_db
def test_second_company_cannot_link_our_customer_to_its_project(api_client_for, users, company, other_ceo):
    """Ссылка на чужой объект в теле запроса не должна ни приниматься, ни подтверждать его существование."""
    world = build_world(company, users["CEO"])
    foreign = api_client_for(other_ceo)
    real = call(foreign, "POST", "/api/v1/projects", {"name": "Чужой", "customer": str(world["customer"].pk)})
    ghost = call(foreign, "POST", "/api/v1/projects", {"name": "Чужой", "customer": NOBODY})
    assert real.status_code == ghost.status_code and real.status_code >= 400, real.content[:200]
    assert real.content == ghost.content


@pytest.mark.django_db
def test_same_names_in_two_companies_do_not_collide(api_client_for, users, company, other_ceo):
    """Сообщение «уже существует» не должно срабатывать на данные другой компании."""
    build_world(company, users["CEO"])
    foreign = api_client_for(other_ceo)
    assert call(foreign, "POST", "/api/v1/suppliers", {"name": "ООО «Поставщик-QA»"}).status_code == 201
    assert call(foreign, "POST", "/api/v1/customers", {"name": "ООО «Заказчик-QA»"}).status_code == 201
    body = {"code": "QA_MAT", "name": "Материалы", "kind": "PROJECT", "budget_item": "MATERIALS"}
    assert call(foreign, "POST", "/api/v1/expense-categories", body).status_code == 201


# ---------- Уровень БД ----------


@pytest.mark.django_db
@pytest.mark.parametrize("table", NEW_TABLES)
def test_new_table_is_company_scoped_with_forced_rls(table):
    assert table in company_tables(), f"{table}: нет company_id или таблица переименована"
    enabled, forced, policies = _rls_state(table)
    assert enabled and forced and policies >= 1, f"{table}: enabled={enabled} forced={forced} policies={policies}"


@pytest.mark.django_db
def test_rls_hides_foreign_rows_in_all_new_tables(users, company, other_company, other_ceo):
    from apps.projects import services as pr

    for comp, boss in ((company, users["CEO"]), (other_company, other_ceo)):
        world = build_world(comp, boss)
        with company_context(comp.pk, user_id=boss.pk, role="CEO"):
            from apps.expenses import services as ex

            ex.replace_rules(world["category"], [{"doc_type": "WAYBILL", "requirement": "REQUIRED"}])
            pr.add_amendment(world["contract"], {"number": "ДС-1", "new_amount": 12000})
            pr.add_stage(world["contract"], {"name": "Аванс", "stage_type": "ADVANCE", "amount": 100,
                                             "due_condition": "AFTER_SIGNING", "due_days": 5})  # fmt: skip
            pr.approve_overrun(project_id=world["project"].pk, budget_item="MATERIALS", amount=10, reason="тест")
    from backend_fixtures import as_owner

    # предусловие считает строки чужой компании правами владельца: под fin_app (строгий режим) их скрывает RLS
    with as_owner(), connection.cursor() as cur:
        for t in NEW_TABLES:
            cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id = %s', [other_company.pk])
            assert cur.fetchone()[0] > 0, f"{t}: нет чужих строк — проверка бессодержательна"
    with rls_context(company.pk, role="CEO"):
        with connection.cursor() as cur:
            for t in NEW_TABLES:
                cur.execute(f'SELECT count(*) FROM "{t}"')
                mine = cur.fetchone()[0]
                cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id = %s', [company.pk])
                assert mine == cur.fetchone()[0] > 0, t
                try:
                    with transaction.atomic():
                        cur.execute(
                            f'UPDATE "{t}" SET company_id = company_id WHERE company_id = %s', [other_company.pk]
                        )
                        assert cur.rowcount == 0, f"{t}: чужие строки доступны на запись"
                except DatabaseError as exc:  # таблица только для добавления: UPDATE запрещён роли приложения
                    assert "permission denied" in str(exc), t


def _overrun(company, ceo):
    from apps.projects import services as pr

    world = build_world(company, ceo)
    with company_context(company.pk, user_id=ceo.pk, role="CEO"):
        approval, _ = pr.approve_overrun(
            project_id=world["project"].pk, budget_item="MATERIALS", amount=10, reason="тест"
        )
    return approval


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE projects_budget_overrun_approval SET amount = 999999 WHERE id = %s",
        "UPDATE projects_budget_overrun_approval SET reason = 'подмена' WHERE id = %s",
        "UPDATE projects_budget_overrun_approval SET payment_request_id = gen_random_uuid() WHERE id = %s",
        "DELETE FROM projects_budget_overrun_approval WHERE id = %s",
    ],
)
@pytest.mark.parametrize("as_app_role", [False, True])
def test_overrun_approval_is_immutable_by_direct_sql(sql, as_app_role, users, company):
    from apps.projects.models import BudgetOverrunApproval

    approval = _overrun(company, users["CEO"])
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            if as_app_role:
                with rls_context(company.pk, user_id=users["CEO"].pk, role="CEO"):
                    with connection.cursor() as cur:
                        cur.execute(sql, [approval.pk])
            else:  # даже владелец таблиц
                with connection.cursor() as cur:
                    cur.execute(sql, [approval.pk])
    with company_context(company.pk):
        fresh = BudgetOverrunApproval.objects.get(pk=approval.pk)
    assert (str(fresh.amount), fresh.reason, fresh.payment_request_id) == ("10.00", "тест", None)


@pytest.mark.django_db
def test_overrun_approval_cannot_be_changed_via_orm_or_api(api_client_for, users, company):
    from apps.projects.models import BudgetOverrunApproval

    approval = _overrun(company, users["CEO"])
    with company_context(company.pk, role="CEO"):
        with pytest.raises(Exception):  # noqa: B017,PT011 — любая ошибка БД/домена допустима, молчаливый успех — нет
            with transaction.atomic():
                BudgetOverrunApproval.objects.filter(pk=approval.pk).update(amount=1)
    path = f"/api/v1/projects/{approval.project_id}/budget-overruns"
    for method in ("put", "patch", "delete"):
        assert getattr(api_client_for("CEO"), method)(path, {}, format="json").status_code in (404, 405)

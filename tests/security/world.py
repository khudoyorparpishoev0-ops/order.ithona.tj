"""Мир вымышленных объектов для независимых проверок модулей AGENT-03 (создаётся через их сервисы под CEO)."""

import uuid
from decimal import Decimal

from apps.core.context import company_context

NOBODY = str(uuid.UUID(int=0xDEAD))  # id, которого нет ни в одной компании


def build_world(company, ceo) -> dict:
    from apps.counterparties import services as cp
    from apps.expenses import services as ex
    from apps.projects import services as pr

    with company_context(company.pk, user_id=ceo.pk, role="CEO"):
        supplier, _ = cp.create_supplier(
            {"name": "ООО «Поставщик-QA»", "tax_id": "010099887", "phone": "+992900000001"}
        )
        customer, _ = cp.create_customer({"name": "ООО «Заказчик-QA»", "tax_id": "020011223"})
        category = ex.create_category(
            {"code": "QA_MAT", "name": "Материалы QA", "kind": "PROJECT", "budget_item": "MATERIALS"}
        )
        planned, _ = pr.create_project(name="Объект QA — план", customer_id=customer.pk)
        suspended, _ = pr.create_project(name="Объект QA — пауза")
        pr.change_status(suspended.pk, "activate")
        pr.change_status(suspended.pk, "suspend", "ожидание")
        project, _ = pr.create_project(name="Объект QA — активный", customer_id=customer.pk)
        pr.change_status(project.pk, "activate")
        contract, _ = pr.create_contract(project, {"number": "Д-QA-1", "amount": Decimal("10000.00")})
        lines = [
            {"budget_item": "MATERIALS", "amount": Decimal("1000.00")},
            {"budget_item": "LABOR", "amount": Decimal("500.00")},
        ]
        budget, _ = pr.create_budget(project, lines, 80)
        budget = pr.approve_budget(budget.pk)
        draft, _ = pr.create_budget(project, lines, 80)
    return {
        "supplier": supplier,
        "customer": customer,
        "category": category,
        "project": project,
        "project_planned": planned,
        "project_suspended": suspended,
        "contract": contract,
        "budget": budget,
        "budget_draft": draft,
    }


def path_for(route, entry, world=None, pk=None) -> str:
    """Путь маршрута с подставленным id объекта мира (или явным pk)."""
    if "<uuid:pk>" not in route.pattern:
        return route.path
    ident = pk if pk is not None else world[entry["obj"]].pk
    return "/" + route.pattern.replace("<uuid:pk>", str(ident))


def call(client, method, path, body=None):
    extra = {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())} if method.upper() != "GET" else {}
    return getattr(client, method.lower())(path, body or {}, format="json", **extra)

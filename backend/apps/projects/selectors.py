"""Чтение данных проектов для других модулей."""
from decimal import Decimal

from .models import Budget, BudgetStatus, Contract, Project, ProjectStatus

# Статусы, в которых по проекту можно создавать заявки.
OPEN_FOR_REQUESTS = (ProjectStatus.PLANNED, ProjectStatus.ACTIVE)


def project_lookup():
    """Краткий список для выбора проекта в заявке: только id и название, без сумм и заказчика."""
    return Project.objects.filter(status__in=OPEN_FOR_REQUESTS).order_by("name").values("id", "name")


def project_codes():
    """Коды открытых проектов для сопоставления при импорте (табель из Excel): только id и код."""
    return Project.objects.filter(status__in=OPEN_FOR_REQUESTS).values("id", "code")


def get_project(project_id):
    return Project.objects.filter(pk=project_id).first()


def is_open_for_requests(project_id) -> bool:
    return Project.objects.filter(pk=project_id, status__in=OPEN_FOR_REQUESTS).exists()


def get_contract(contract_id):
    return Contract.objects.filter(pk=contract_id).first()


def approved_budget(project_id):
    return Budget.objects.filter(project_id=project_id, status=BudgetStatus.APPROVED).first()


def budget_limits(project_id) -> dict[str, Decimal]:
    budget = approved_budget(project_id)
    return {line.budget_item: line.amount for line in budget.lines.all()} if budget else {}


def get_stage(stage_id, contract_id=None):
    from .models import ContractStage

    qs = ContractStage.objects.filter(pk=stage_id)
    if contract_id is not None:
        qs = qs.filter(contract_id=contract_id)
    return qs.first()


def customer_contracts(customer_id, currency=None):
    """Договоры заказчика (через проекты) — для распределения поступления (решение №82)."""
    qs = Contract.objects.filter(project__customer_id=customer_id).select_related("project").order_by("number")
    if currency:
        qs = qs.filter(currency_id=currency)
    return list(qs)

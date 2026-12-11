from django.db import transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import company_context, current_role

from . import defaults
from .models import ExpenseCategory, RequiredDocumentRule


def seed_defaults(company_id) -> int:
    """Создаёт категории и матрицу документов по умолчанию. Повторный вызов ничего не дублирует."""
    created = 0
    with transaction.atomic(), company_context(company_id):
        for order, (code, name, kind, item, capital, rules) in enumerate(defaults.CATEGORIES, start=1):
            cat, was_created = ExpenseCategory.unscoped.get_or_create(
                company_id=company_id, code=code,
                defaults={"name": name, "kind": kind, "budget_item": item, "is_capital_asset": capital,
                          "sort_order": order},
            )
            if not was_created:
                continue
            created += 1
            for doc_type, requirement in rules:
                RequiredDocumentRule.unscoped.create(
                    company_id=company_id, category=cat, doc_type=doc_type, requirement=requirement,
                    min_amount=defaults.CONTRACT_THRESHOLD if requirement == "CONDITIONAL" else None,
                    max_amount=defaults.ACKNOWLEDGEMENT_LIMIT if doc_type == "ACKNOWLEDGEMENT" else None,
                )
    return created


def _require_ceo():
    if current_role() != "CEO":
        raise DomainError("forbidden", "Действие доступно только генеральному директору", status=403)


def create_category(data):
    _require_ceo()
    if ExpenseCategory.objects.filter(code=data["code"]).exists():
        raise DomainError("code_already_exists", "Категория с таким кодом уже существует", status=409)
    cat = ExpenseCategory.objects.create(**data)
    audit.record("expense_category.created", object_type="expense_category", object_id=cat.pk,
                 data={"code": cat.code})
    return cat


def update_category(cat, data):
    _require_ceo()
    before = {k: str(getattr(cat, k)) for k in data}
    for key, value in data.items():
        setattr(cat, key, value)
    cat.save()
    audit.record("expense_category.updated", object_type="expense_category", object_id=cat.pk,
                 data={"before": before, "after": {k: str(getattr(cat, k)) for k in before}})
    return cat


def replace_rules(cat, rules):
    """Полная замена строк матрицы для категории (только CEO, с записью в аудит)."""
    _require_ceo()
    seen = set()
    for rule in rules:
        key = (rule["doc_type"], rule.get("payment_form", "ANY"))
        if key in seen:
            raise DomainError("duplicate_rule", "Повтор типа документа в матрице", status=422)
        seen.add(key)
    before = list(cat.document_rules.values("doc_type", "requirement", "payment_form", "min_amount", "max_amount"))
    with transaction.atomic():
        RequiredDocumentRule.objects.filter(category=cat).delete()
        for rule in rules:
            RequiredDocumentRule.objects.create(category=cat, **rule)
    audit.record("required_documents.replaced", object_type="expense_category", object_id=cat.pk,
                 data={"before": before, "after": rules})
    return cat

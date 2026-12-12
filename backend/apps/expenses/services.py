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
        raise DomainError("not_found", "Не найдено", status=404)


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


# ---------- Административный бюджет (A3-05b, T2) ----------
# Только план и сравнение с фактом. Блокировки утверждения заявок по административному бюджету нет:
# правило контроля не утверждено директором (OPEN_QUESTIONS.md, вопрос 102).

def _admin_lines(lines):
    from decimal import Decimal

    from .models import CategoryKind

    seen, out = set(), []
    for line in lines:
        cat = ExpenseCategory.objects.filter(pk=line["category_id"]).first()
        if cat is None or cat.kind != CategoryKind.ADMINISTRATIVE:
            raise DomainError("invalid_category", "Категория должна быть административной", status=422)
        month, amount = int(line["month"]), Decimal(str(line["amount"]))
        if not 1 <= month <= 12:
            raise DomainError("invalid_month", "Месяц — от 1 до 12", status=422)
        if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
            raise DomainError("invalid_amount", "Сумма — неотрицательная, не более двух знаков", status=422)
        if (cat.pk, month) in seen:
            raise DomainError("duplicate_line", "Категория и месяц повторяются", status=422)
        seen.add((cat.pk, month))
        out.append({"category": cat, "month": month, "amount": amount})
    return out


def create_admin_budget(year: int, lines: list, idempotency_key: str):
    from .models import AdminBudget, AdminBudgetLine, AdminBudgetStatus

    _require_ceo()
    found = AdminBudget.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    if not 2026 <= int(year) <= 2100:
        raise DomainError("invalid_year", "Недопустимый год", status=422)
    clean = _admin_lines(lines)
    with transaction.atomic():
        if AdminBudget.objects.select_for_update().filter(year=year, status=AdminBudgetStatus.DRAFT).exists():
            raise DomainError("draft_exists", "На этот год уже есть черновик", status=409)
        version = (AdminBudget.objects.filter(year=year).order_by("-version").values_list("version", flat=True)
                   .first() or 0) + 1
        budget = AdminBudget.objects.create(year=year, version=version, idempotency_key=idempotency_key)
        for line in clean:
            AdminBudgetLine.objects.create(budget=budget, **line)
        audit.record("admin_budget.created", object_type="admin_budget", object_id=budget.pk,
                     data={"year": year, "version": version})
    return budget, True


def update_admin_budget(budget_id, lines: list):
    from .models import AdminBudget, AdminBudgetLine, AdminBudgetStatus

    _require_ceo()
    clean = _admin_lines(lines)
    with transaction.atomic():
        budget = AdminBudget.objects.select_for_update().filter(pk=budget_id).first()
        if budget is None:
            raise DomainError("not_found", "Не найдено", status=404)
        if budget.status != AdminBudgetStatus.DRAFT:
            raise DomainError("budget_not_draft", "Изменять можно только черновик; создайте новую версию", status=409)
        budget.lines.all().delete()
        for line in clean:
            AdminBudgetLine.objects.create(budget=budget, **line)
        audit.record("admin_budget.updated", object_type="admin_budget", object_id=budget.pk,
                     data={"lines": len(clean)})
    return budget


def approve_admin_budget(budget_id):
    from django.utils import timezone

    from apps.core.context import current_user_id

    from .models import AdminBudget, AdminBudgetStatus

    _require_ceo()
    with transaction.atomic():
        budget = AdminBudget.objects.select_for_update().filter(pk=budget_id).first()
        if budget is None:
            raise DomainError("not_found", "Не найдено", status=404)
        if budget.status == AdminBudgetStatus.APPROVED:
            return budget
        if budget.status != AdminBudgetStatus.DRAFT:
            raise DomainError("budget_not_draft", "Утвердить можно только черновик", status=409)
        if not budget.lines.exists():
            raise DomainError("budget_empty", "В бюджете нет строк", status=422)
        AdminBudget.objects.filter(year=budget.year, status=AdminBudgetStatus.APPROVED).update(
            status=AdminBudgetStatus.SUPERSEDED)
        budget.status, budget.approved_by_id, budget.approved_at = (
            AdminBudgetStatus.APPROVED, current_user_id(), timezone.now())
        budget.save(update_fields=["status", "approved_by", "approved_at"])
        audit.record("admin_budget.approved", object_type="admin_budget", object_id=budget.pk,
                     data={"year": budget.year, "version": budget.version,
                           "total": f"{sum(line.amount for line in budget.lines.all()):.2f}"})
    return budget

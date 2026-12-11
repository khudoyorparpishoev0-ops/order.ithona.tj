"""Чтение для других модулей (requests, documents)."""
from decimal import Decimal

from .models import ExpenseCategory, RequiredDocumentRule


def get_category(category_id):
    return ExpenseCategory.objects.filter(pk=category_id).first()


def active_categories():
    return ExpenseCategory.objects.filter(is_active=True)


def required_documents(category_id, amount_base: Decimal, payment_form: str = "ANY"):
    """Требования к комплекту документов для суммы и формы оплаты.

    Возвращает {"required": [doc_type…], "alternatives": [doc_type…], "acknowledgement_allowed": bool}.
    Комплект полон, если есть все required и хотя бы один из alternatives (когда список не пуст).
    """
    required, alternatives, ack_allowed = [], [], False
    rules = RequiredDocumentRule.objects.filter(category_id=category_id, payment_form__in=["ANY", payment_form])
    for rule in rules.order_by("doc_type"):
        if rule.doc_type == "ACKNOWLEDGEMENT":
            if rule.max_amount is not None and amount_base > rule.max_amount:
                continue  # расписка сверх лимита не принимается
            ack_allowed = True
        if rule.requirement == "REQUIRED":
            required.append(rule.doc_type)
        elif rule.requirement == "ALTERNATIVE":
            alternatives.append(rule.doc_type)
        elif rule.requirement == "CONDITIONAL" and rule.min_amount is not None and amount_base >= rule.min_amount:
            required.append(rule.doc_type)
    return {"required": required, "alternatives": alternatives, "acknowledgement_allowed": ack_allowed}

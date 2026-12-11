from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel


class BudgetItem(models.TextChoices):
    """Статьи бюджета проекта (канон §5; LABOR добавлена решением директора №8)."""

    LABOR = "LABOR", "Оплата труда"
    EQUIPMENT = "EQUIPMENT", "Оборудование"
    MATERIALS = "MATERIALS", "Материалы"
    INSTALLATION = "INSTALLATION", "Монтаж"
    SUBCONTRACTORS = "SUBCONTRACTORS", "Субподрядчики"
    TRANSPORT = "TRANSPORT", "Транспорт"
    MEALS = "MEALS", "Питание"
    TRAVEL = "TRAVEL", "Командировки"
    EQUIPMENT_RENTAL = "EQUIPMENT_RENTAL", "Аренда оборудования"
    OTHER = "OTHER", "Прочие расходы"


class CategoryKind(models.TextChoices):
    PROJECT = "PROJECT", "Расход проекта"
    ADMINISTRATIVE = "ADMINISTRATIVE", "Административный расход"
    CAPITAL_ASSET = "CAPITAL_ASSET", "Долгосрочный актив"
    SUPPLIER_ADVANCE = "SUPPLIER_ADVANCE", "Аванс поставщику"


class ExpenseCategory(CompanyScopedModel):
    code = models.CharField(max_length=48)
    name = models.CharField(max_length=128)
    kind = models.CharField(max_length=24, choices=CategoryKind.choices)
    # Для расходов проекта — статья бюджета; счёт расхода определяет матрица проводок (5010/5020/6010/6020/1500).
    budget_item = models.CharField(max_length=24, choices=BudgetItem.choices, blank=True)
    is_capital_asset = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "expenses_category"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="expense_category_code_unique")]
        ordering = ["sort_order", "code"]

    def __str__(self):
        return self.code


class DocType(models.TextChoices):
    WAYBILL = "WAYBILL", "Накладная"
    CASH_RECEIPT = "CASH_RECEIPT", "Кассовый чек"
    SALES_RECEIPT = "SALES_RECEIPT", "Товарный чек"
    CONTRACT = "CONTRACT", "Договор"
    INVOICE = "INVOICE", "Счёт"
    PAYMENT_ORDER = "PAYMENT_ORDER", "Платёжное поручение"
    ACCEPTANCE_ACT = "ACCEPTANCE_ACT", "Акт выполненных работ"
    RECEIPT_SLIP = "RECEIPT_SLIP", "Квитанция"
    ACKNOWLEDGEMENT = "ACKNOWLEDGEMENT", "Расписка"
    PAYROLL_SHEET = "PAYROLL_SHEET", "Ведомость"


class Requirement(models.TextChoices):
    REQUIRED = "REQUIRED", "Обязателен"
    ALTERNATIVE = "ALTERNATIVE", "Один из альтернативных"
    CONDITIONAL = "CONDITIONAL", "По условию (сумма не ниже порога)"


class PaymentForm(models.TextChoices):
    ANY = "ANY", "Любая"
    CASH = "CASH", "Наличные"
    NONCASH = "NONCASH", "Безналичные"


class RequiredDocumentRule(CompanyScopedModel):
    """Строка матрицы обязательных документов (WORKFLOWS.md §5.2). Изменяет только CEO."""

    category = models.ForeignKey(ExpenseCategory, on_delete=models.CASCADE, related_name="document_rules")
    doc_type = models.CharField(max_length=24, choices=DocType.choices)
    requirement = models.CharField(max_length=16, choices=Requirement.choices)
    payment_form = models.CharField(max_length=8, choices=PaymentForm.choices, default=PaymentForm.ANY)
    # CONDITIONAL: документ обязателен, если сумма заявки (TJS) не ниже порога.
    min_amount = MoneyField(null=True, blank=True)
    # Расписка допустима только до этой суммы (TJS).
    max_amount = MoneyField(null=True, blank=True)

    class Meta:
        db_table = "expenses_required_document_rule"
        constraints = [
            models.UniqueConstraint(fields=["company", "category", "doc_type", "payment_form"],
                                    name="required_doc_rule_unique"),
        ]

    def __str__(self):
        return f"{self.category_id}:{self.doc_type}:{self.requirement}"

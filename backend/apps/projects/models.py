from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel, Currency
from apps.expenses.models import BudgetItem


class ProjectStatus(models.TextChoices):
    PLANNED = "PLANNED", "Запланирован"
    ACTIVE = "ACTIVE", "В работе"
    SUSPENDED = "SUSPENDED", "Приостановлен"
    COMPLETED = "COMPLETED", "Завершён"
    CANCELLED = "CANCELLED", "Отменён"


class Project(CompanyScopedModel):
    """Проект. Создаёт и видит только CEO; остальным ролям доступен краткий список (id, название)."""

    code = models.CharField(max_length=32)
    name = models.CharField(max_length=255)
    customer = models.ForeignKey("counterparties.Customer", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    status = models.CharField(max_length=16, choices=ProjectStatus.choices, default=ProjectStatus.PLANNED)
    description = models.TextField(blank=True)
    status_reason = models.CharField(max_length=512, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_project"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="project_code_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="project_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
        ]

    def __str__(self):
        return self.code


class Contract(CompanyScopedModel):
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="contracts")
    number = models.CharField(max_length=64)
    signed_on = models.DateField(null=True, blank=True)
    amount = MoneyField()
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+", default="TJS")
    payment_terms = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_contract"
        constraints = [
            models.UniqueConstraint(fields=["company", "project", "number"], name="contract_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="contract_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="contract_amount_positive"),
        ]

    def __str__(self):
        return self.number


class ContractAmendment(CompanyScopedModel):
    """Допсоглашение: исходный договор не правится, действующая сумма = последняя new_amount."""

    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name="amendments")
    number = models.CharField(max_length=64)
    signed_on = models.DateField(null=True, blank=True)
    new_amount = MoneyField()
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_contract_amendment"
        constraints = [
            models.UniqueConstraint(fields=["company", "contract", "number"], name="amendment_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="amendment_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(new_amount__gt=0), name="amendment_amount_positive"),
        ]


class StageType(models.TextChoices):
    ADVANCE = "ADVANCE", "Аванс"
    MILESTONE = "MILESTONE", "Этап"
    FINAL = "FINAL", "Окончательный расчёт"


class DueCondition(models.TextChoices):
    FIXED_DATE = "FIXED_DATE", "Фиксированная дата"
    AFTER_SIGNING = "AFTER_SIGNING", "Через N дней после подписания договора"
    AFTER_ACCEPTANCE = "AFTER_ACCEPTANCE", "Через N дней после приёмки работ"


class ContractStage(CompanyScopedModel):
    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name="stages")
    position = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=255)
    stage_type = models.CharField(max_length=16, choices=StageType.choices)
    amount = MoneyField()
    due_condition = models.CharField(max_length=24, choices=DueCondition.choices)
    due_days = models.PositiveIntegerField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_contract_stage"
        ordering = ["position"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="stage_amount_positive"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="stage_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
        ]


class BudgetStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    APPROVED = "APPROVED", "Утверждён"
    SUPERSEDED = "SUPERSEDED", "Заменён новой версией"


class Budget(CompanyScopedModel):
    """Версия бюджета проекта в базовой валюте (TJS). Действует ровно одна версия APPROVED."""

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="budgets")
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=BudgetStatus.choices, default=BudgetStatus.DRAFT)
    warn_threshold_pct = models.PositiveIntegerField(default=80)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_budget"
        constraints = [
            models.UniqueConstraint(fields=["company", "project", "version"], name="budget_version_unique"),
            models.UniqueConstraint(fields=["project"], condition=models.Q(status="APPROVED"),
                                    name="budget_one_approved_per_project"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="budget_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(warn_threshold_pct__gte=1, warn_threshold_pct__lte=100),
                                   name="budget_threshold_range"),
        ]


class BudgetLine(CompanyScopedModel):
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="lines")
    budget_item = models.CharField(max_length=24, choices=BudgetItem.choices)
    amount = MoneyField()

    class Meta:
        db_table = "projects_budget_line"
        constraints = [
            models.UniqueConstraint(fields=["budget", "budget_item"], name="budget_line_item_unique"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="budget_line_non_negative"),
        ]


class BudgetOverrunApproval(CompanyScopedModel):
    """Разрешение CEO на превышение бюджета. Неизменяемо (триггер БД)."""

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="overrun_approvals")
    budget_item = models.CharField(max_length=24, choices=BudgetItem.choices)
    # Заявка, под которую дано разрешение (модуль requests появится позже, поэтому без FK).
    payment_request_id = models.UUIDField(null=True, blank=True)
    amount = MoneyField()  # сумма, на которую разрешено превысить лимит статьи (TJS)
    reason = models.TextField()
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "projects_budget_overrun_approval"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="overrun_amount_positive"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="overrun_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
        ]

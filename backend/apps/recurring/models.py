"""Графики регулярных платежей. Проводок модуль не создаёт: по графику формируются обычные заявки,
оплату выполняет ответственный вручную — система деньги не переводит."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel, MoneyField
from apps.expenses.models import BudgetItem

USER = settings.AUTH_USER_MODEL


class ScheduleStatus(models.TextChoices):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    SUSPENDED = "SUSPENDED"
    EXPIRED = "EXPIRED"


class Periodicity(models.TextChoices):
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    QUARTERLY = "QUARTERLY"
    YEARLY = "YEARLY"


class RecurringSchedule(CompanyScopedModel):
    number = models.BigIntegerField()
    title = models.CharField(max_length=255)
    payee = models.CharField(max_length=255, blank=True)  # получатель словами, если нет карточки поставщика
    supplier = models.ForeignKey("counterparties.Supplier", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    expense_category = models.ForeignKey("expenses.ExpenseCategory", on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey("projects.Project", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    budget_item = models.CharField(max_length=24, choices=BudgetItem.choices, blank=True)
    amount = MoneyField()
    approved_limit = MoneyField()
    currency = models.CharField(max_length=3, default="TJS")
    periodicity = models.CharField(max_length=12, choices=Periodicity.choices, default=Periodicity.MONTHLY)
    pay_day = models.PositiveSmallIntegerField()  # день месяца 1–31; для WEEKLY — день недели 1 (пн) – 7 (вс)
    responsible = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    required_doc_types = models.JSONField(default=list, blank=True)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=ScheduleStatus.choices, default=ScheduleStatus.DRAFT)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    status_comment = models.TextField(blank=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "recurring_schedule"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="recurring_schedule_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="recurring_schedule_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(amount__gt=Decimal("0")), name="recurring_amount_positive"),
            models.CheckConstraint(condition=models.Q(approved_limit__gte=models.F("amount")),
                                   name="recurring_limit_covers_amount"),
            models.CheckConstraint(condition=models.Q(pay_day__gte=1, pay_day__lte=31), name="recurring_pay_day"),
        ]


class RecurringOccurrence(CompanyScopedModel):
    """Одна заявка на график и период: уникальность — защита от повторного формирования (T-35, T-44)."""

    schedule = models.ForeignKey(RecurringSchedule, on_delete=models.PROTECT, related_name="occurrences")
    period_start = models.DateField()
    due_date = models.DateField()
    payment_request = models.OneToOneField("requests.PaymentRequest", on_delete=models.PROTECT, related_name="+")
    auto_approved = models.BooleanField(default=False)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recurring_occurrence"
        ordering = ["-due_date"]
        constraints = [
            models.UniqueConstraint(fields=["schedule", "period_start"], name="recurring_occurrence_period_unique"),
        ]

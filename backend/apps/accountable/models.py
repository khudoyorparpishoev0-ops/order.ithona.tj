"""Подотчётные средства: выдача по утверждённой заявке и возврат кассиру — передачи treasury через 1040."""
from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel

USER = settings.AUTH_USER_MODEL


class MoveStatus(models.TextChoices):
    CREATED = "CREATED", "Создано"
    SENT = "SENT", "Передано, ожидает подтверждения"
    RECEIVED = "RECEIVED", "Получено"
    DISCREPANCY = "DISCREPANCY", "Расхождение"
    CANCELLED = "CANCELLED", "Отменено"


class AccountableIssue(CompanyScopedModel):
    request = models.ForeignKey("requests.PaymentRequest", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    from_account_id = models.UUIDField()
    money_account_id = models.UUIDField()  # подотчётный счёт сотрудника (1100)
    currency = models.CharField(max_length=3)
    amount = MoneyField()
    received_amount = MoneyField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=MoveStatus.choices, default=MoveStatus.CREATED)
    transfer_id = models.UUIDField()
    purpose = models.CharField(max_length=500)
    report_due_on = models.DateField()
    issued_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "accountable_issue"
        constraints = [models.UniqueConstraint(fields=["company", "idempotency_key"], name="acc_issue_idem_unique"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="acc_issue_amount_positive")]
        ordering = ["-created_at"]


class AccountableReturn(CompanyScopedModel):
    request = models.ForeignKey("requests.PaymentRequest", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    money_account_id = models.UUIDField()
    to_account_id = models.UUIDField()
    receiver = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3)
    amount = MoneyField()
    received_amount = MoneyField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=MoveStatus.choices, default=MoveStatus.SENT)
    transfer_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "accountable_return"
        constraints = [models.UniqueConstraint(fields=["company", "idempotency_key"], name="acc_return_idem_unique"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="acc_return_amount_positive")]
        ordering = ["-created_at"]

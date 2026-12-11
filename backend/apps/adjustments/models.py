from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import CompanyScopedModel

USER = settings.AUTH_USER_MODEL


class AdjustmentStatus(models.TextChoices):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    POSTED = "POSTED"


class TargetType(models.TextChoices):
    JOURNAL_ENTRY = "journal_entry"
    CASH_RECONCILIATION = "cash_reconciliation"
    TRANSFER = "transfer"


class AdjustmentKind(models.TextChoices):
    REVERSAL = "REVERSAL"  # сторно проводки
    CORRECTION = "CORRECTION"  # сторно + корректирующая проводка с правильными данными
    CASH_SHORTAGE = "CASH_SHORTAGE"
    CASH_SURPLUS = "CASH_SURPLUS"
    TRANSFER_DISCREPANCY = "TRANSFER_DISCREPANCY"


class AdjustmentRequest(CompanyScopedModel):
    """Запрос на корректировку. Проведённые операции исправляются только так (канон §1.3), в том числе для CEO."""

    number = models.BigIntegerField()
    target_type = models.CharField(max_length=24, choices=TargetType.choices)
    target_id = models.UUIDField()
    kind = models.CharField(max_length=24, choices=AdjustmentKind.choices)
    status = models.CharField(max_length=10, choices=AdjustmentStatus.choices, default=AdjustmentStatus.REQUESTED)
    reason = models.TextField()
    original_data = models.JSONField(default=dict)  # «было» — заполняет сервер
    corrected_data = models.JSONField(default=dict)  # «стало»
    requested_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(USER, null=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True)
    decision_comment = models.TextField(blank=True)
    self_approved = models.BooleanField(default=False)  # директор утвердил собственный запрос — фиксируется
    posted_at = models.DateTimeField(null=True)
    reversal_entry_id = models.UUIDField(null=True, blank=True)
    result_entry_id = models.UUIDField(null=True, blank=True)
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=200)

    class Meta:
        db_table = "adjustments_adjustment_request"
        ordering = ["-requested_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="adjustment_idem_unique"),
            models.UniqueConstraint(fields=["company", "number"], name="adjustment_number_unique"),
            models.UniqueConstraint(fields=["company", "target_type", "target_id"],
                                    condition=Q(status__in=["REQUESTED", "APPROVED"]),
                                    name="adjustment_one_open_per_target"),
            models.CheckConstraint(condition=~Q(reason=""), name="adjustment_reason_required"),
            models.CheckConstraint(
                condition=Q(status="REQUESTED", decided_by__isnull=True) | (~Q(status="REQUESTED")
                                                                           & Q(decided_by__isnull=False)),
                name="adjustment_decision_recorded"),
        ]
        indexes = [models.Index(fields=["company", "status"]), models.Index(fields=["company", "requested_by"])]

    def __str__(self):
        return f"adjustment {self.number} {self.kind} {self.status}"

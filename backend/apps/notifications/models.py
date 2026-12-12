from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import CompanyScopedModel


class Severity(models.TextChoices):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class Kind(models.TextChoices):
    REQUEST_SUBMITTED = "REQUEST_SUBMITTED"                    # новая заявка на утверждение → директор
    REQUEST_ADDITIONAL_REQUESTED = "REQUEST_ADDITIONAL_REQUESTED"  # запрос превышения утверждённой суммы → директор
    REQUEST_OVER_LIMIT = "REQUEST_OVER_LIMIT"                  # оплата сверх утверждённой суммы → директор
    REQUEST_APPROVED = "REQUEST_APPROVED"                      # решение по заявке → инициатор
    REQUEST_RETURNED = "REQUEST_RETURNED"
    REQUEST_REJECTED = "REQUEST_REJECTED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"                        # заявка превышает лимит статьи бюджета → директор
    BUDGET_WARNING = "BUDGET_WARNING"                          # заявка приближает статью к лимиту → директор
    DOCUMENTS_TO_VERIFY = "DOCUMENTS_TO_VERIFY"                # документы переданы на проверку → директор
    DOCUMENTS_MISSING = "DOCUMENTS_MISSING"                    # закрытие отклонено: нет документов → ответственный
    CASH_DISCREPANCY = "CASH_DISCREPANCY"                      # расхождение сверки кассы → директор
    TRANSFER_DISCREPANCY = "TRANSFER_DISCREPANCY"              # расхождение при получении передачи → директор
    ADJUSTMENT_REQUESTED = "ADJUSTMENT_REQUESTED"              # корректировка на утверждении → директор
    ADJUSTMENT_DECIDED = "ADJUSTMENT_DECIDED"                  # решение по корректировке → автор запроса
    SECURITY_ACCESS_DENIED = "SECURITY_ACCESS_DENIED"
    REPORT_EXPORTED = "REPORT_EXPORTED"          # попытка доступа к закрытому → директор


class Notification(CompanyScopedModel):
    """Внутреннее уведомление. Текст не хранится: клиент собирает его из `kind` и `params` на языке пользователя.
    В `params` нет сумм, остатков и названий счетов — только номера объектов и коды причин."""

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=40, choices=Kind.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.INFO)
    params = models.JSONField(default=dict)
    object_type = models.CharField(max_length=40, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    is_confidential = models.BooleanField(default=False)
    dedup_key = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notifications_notification"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["recipient", "read_at", "-created_at"], name="notif_recipient_unread")]
        constraints = [
            models.UniqueConstraint(fields=["recipient", "dedup_key"], condition=~Q(dedup_key=""),
                                    name="notif_dedup_per_recipient"),
            models.CheckConstraint(condition=Q(severity__in=Severity.values), name="notif_severity_valid"),
        ]

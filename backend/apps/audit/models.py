from django.db import models

from apps.core.models import Company, UUIDModel


class AuditEvent(UUIDModel):
    """Журнал аудита. Только вставка: UPDATE/DELETE запрещены триггером БД. Хеш-цепочка по компании."""

    company = models.ForeignKey(Company, null=True, on_delete=models.PROTECT, related_name="+")
    seq = models.BigIntegerField()
    created_at = models.DateTimeField()
    actor_id = models.UUIDField(null=True)
    actor_role = models.CharField(max_length=20, blank=True)
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    data = models.JSONField(default=dict)
    ip = models.GenericIPAddressField(null=True)
    prev_hash = models.CharField(max_length=64)
    hash = models.CharField(max_length=64)

    class Meta:
        db_table = "audit_event"
        constraints = [
            models.UniqueConstraint(fields=["company", "seq"], name="audit_chain_seq_unique", nulls_distinct=False)
        ]
        indexes = [models.Index(fields=["company", "object_type", "object_id"])]

    def __str__(self):
        return f"{self.seq}:{self.action}"

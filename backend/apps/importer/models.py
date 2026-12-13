"""Пакеты импорта истории 2026 (A5-04). Только CEO; строки всегда конфиденциальны (CHECK + RLS-политика CEO).

Пакет хранит разобранные строки и предварительный просмотр; в главную книгу пишет только команда подтверждения
через `ledger.services.switch_opening_source` (атомарно, с резервной копией и сверкой). Статусы — технические
(канон статусов пакета импорта не задаёт): DRAFT → PREVIEWED → CONFIRMED; CANCELLED — отказ до проведения.
"""
from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel


class ImportBatchStatus(models.TextChoices):
    PREVIEWED = "PREVIEWED"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class ImportBatch(CompanyScopedModel):
    filename = models.CharField(max_length=255)
    file_sha256 = models.CharField(max_length=64)
    mapping = models.JSONField()
    status = models.CharField(max_length=16, choices=ImportBatchStatus.choices, default=ImportBatchStatus.PREVIEWED)
    preview = models.JSONField()
    rows_total = models.PositiveIntegerField(default=0)
    errors_total = models.PositiveIntegerField(default=0)
    attachments = models.JSONField(default=list)  # id сохранённых файлов documents (PDF/изображения)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    is_confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "importer_import_batch"
        constraints = [
            models.CheckConstraint(condition=models.Q(is_confidential=True), name="import_batch_always_confidential"),
            models.UniqueConstraint(fields=["company", "file_sha256"],
                                    condition=~models.Q(status="CANCELLED"), name="import_batch_file_once"),
        ]


class ImportKey(CompanyScopedModel):
    """Ключи дубликатов строк подтверждённых пакетов: повторный импорт той же операции отвергается."""

    key = models.CharField(max_length=64)
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT, related_name="keys")
    is_confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "importer_import_key"
        constraints = [
            models.UniqueConstraint(fields=["company", "key"], name="import_key_unique"),
            models.CheckConstraint(condition=models.Q(is_confidential=True), name="import_key_always_confidential"),
        ]

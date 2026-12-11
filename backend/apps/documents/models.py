"""Защищённое хранение файлов и первичные документы.

Файл никогда не отдаётся напрямую из хранилища: только через API с проверкой прав объекта-владельца.
Бизнес-команды (проверка документа бухгалтером/директором, признание расхода) реализует модуль
requests поверх сервисов этого модуля.
"""
from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel, Currency


class DocType(models.TextChoices):
    WAYBILL = "WAYBILL", "Накладная"
    CASH_RECEIPT = "CASH_RECEIPT", "Кассовый чек"
    SALES_RECEIPT = "SALES_RECEIPT", "Товарный чек"
    CONTRACT = "CONTRACT", "Договор"
    INVOICE = "INVOICE", "Счёт"
    PAYMENT_ORDER = "PAYMENT_ORDER", "Платёжное поручение"
    ACT = "ACT", "Акт выполненных работ"
    RECEIPT = "RECEIPT", "Квитанция"
    IOU = "IOU", "Расписка"
    OTHER = "OTHER", "Прочее"


# Документы, подтверждающие получение товара/услуги (канон §9: накладная, акт, чек с товаром).
# Договор, счёт и платёжное поручение получение не подтверждают.
CONFIRMS_RECEIPT_BY_DEFAULT = frozenset({DocType.WAYBILL, DocType.ACT, DocType.SALES_RECEIPT})


class VerificationStatus(models.TextChoices):
    REGISTERED = "REGISTERED", "Зарегистрирован, не проверен"
    VERIFIED = "VERIFIED", "Проверен"
    REJECTED = "REJECTED", "Отклонён"


class AvStatus(models.TextChoices):
    CLEAN = "CLEAN", "Проверен антивирусом"
    SKIPPED = "SKIPPED", "Антивирусная проверка не выполнялась"


class Document(CompanyScopedModel):
    """Первичный документ. После проверки (VERIFIED) реквизиты неизменяемы (триггер БД)."""

    doc_type = models.CharField(max_length=20, choices=DocType.choices)
    number = models.CharField(max_length=64, blank=True)
    doc_date = models.DateField()
    # Подтверждённая дата получения товара/услуги — дата признания расхода (решения №27, №37).
    received_on = models.DateField(null=True, blank=True)
    confirms_receipt = models.BooleanField()
    supplier = models.ForeignKey(
        "counterparties.Supplier", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    total_amount = MoneyField()
    content_hash = models.CharField(max_length=64, blank=True)
    verification_status = models.CharField(
        max_length=12, choices=VerificationStatus.choices, default=VerificationStatus.REGISTERED
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.CharField(max_length=500, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "documents_document"
        indexes = [
            models.Index(fields=["company", "content_hash"]),
            models.Index(fields=["company", "supplier", "number", "doc_date"]),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(total_amount__gt=0), name="document_amount_positive"),
            models.CheckConstraint(
                condition=models.Q(verification_status__in=VerificationStatus.values), name="document_status_valid"
            ),
            models.CheckConstraint(
                condition=~models.Q(verification_status="VERIFIED")
                | (models.Q(verified_by__isnull=False) & models.Q(verified_at__isnull=False)),
                name="document_verified_has_verifier",
            ),
            models.CheckConstraint(
                condition=~(models.Q(verification_status="VERIFIED") & models.Q(confirms_receipt=True))
                | models.Q(received_on__isnull=False),
                name="document_verified_receipt_has_date",
            ),
        ]

    def __str__(self):
        return f"{self.doc_type} {self.number}"


class StoredFile(CompanyScopedModel):
    """Файл в защищённом хранилище. Содержимое неизменяемо; закреплённый (is_locked) файл неудаляем."""

    document = models.ForeignKey(Document, null=True, blank=True, on_delete=models.PROTECT, related_name="files")
    # Ссылка на объект-владельца (например, "payment_request" + id): права на файл = права на владельца.
    owner_type = models.CharField(max_length=64, blank=True)
    owner_id = models.UUIDField(null=True, blank=True)
    original_name = models.CharField(max_length=255)
    storage_key = models.CharField(max_length=255, unique=True)
    sha256 = models.CharField(max_length=64)
    size = models.BigIntegerField()
    mime = models.CharField(max_length=100)
    av_status = models.CharField(max_length=10, choices=AvStatus.choices)
    is_confidential = models.BooleanField(default=False)
    # Файл привязан к проведённой операции: удаление и перепривязка запрещены триггером БД.
    is_locked = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "documents_stored_file"
        indexes = [
            models.Index(fields=["company", "sha256"]),
            models.Index(fields=["company", "owner_type", "owner_id"]),
        ]
        constraints = [models.CheckConstraint(condition=models.Q(size__gt=0), name="stored_file_size_positive")]

    def __str__(self):
        return self.original_name


class DocumentAllocation(CompanyScopedModel):
    """Распределение суммы документа на объект учёта (заявку). Сумма распределений ≤ суммы документа."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="allocations")
    target_type = models.CharField(max_length=64, default="payment_request")
    target_id = models.UUIDField()
    amount = MoneyField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "documents_document_allocation"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="documents_allocation_amount_positive"),
            models.UniqueConstraint(fields=["document", "target_type", "target_id"], name="allocation_target_unique"),
        ]
        indexes = [models.Index(fields=["company", "target_type", "target_id"])]

    def __str__(self):
        return f"{self.document_id}→{self.target_type}:{self.target_id}={self.amount}"


class DownloadLink(CompanyScopedModel):
    """Одноразовая короткоживущая ссылка на файл. Хранится только хеш токена; привязана к пользователю."""

    file = models.ForeignKey(StoredFile, on_delete=models.CASCADE, related_name="links")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "documents_download_link"

    def __str__(self):
        return f"link:{self.file_id}"

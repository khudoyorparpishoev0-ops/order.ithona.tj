"""Финансовые заявки: согласование, оплаты, документы, признание расхода (решения директора №2, №27, №28, №37)."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField, QuantityField, RateField
from apps.core.models import CompanyScopedModel
from apps.expenses.models import BudgetItem, DocType

USER = settings.AUTH_USER_MODEL
ZERO = Decimal("0.00")


class ApprovalStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    SUBMITTED = "SUBMITTED", "Отправлена"
    RETURNED = "RETURNED", "Возвращена на доработку"
    APPROVED = "APPROVED", "Утверждена"
    REJECTED = "REJECTED", "Отклонена"
    CANCELLED = "CANCELLED", "Отменена"


class PaymentStatus(models.TextChoices):
    UNPAID = "UNPAID", "Не оплачена"
    PARTIALLY_PAID = "PARTIALLY_PAID", "Оплачена частично"
    PAID = "PAID", "Оплачена"
    OVERPAID = "OVERPAID", "Оплачено сверх утверждённого"


class DocumentStatus(models.TextChoices):
    NONE = "NONE", "Документов нет"
    PARTIAL = "PARTIAL", "Документы частично"
    COMPLETE = "COMPLETE", "Комплект собран, не проверен"
    VERIFIED = "VERIFIED", "Проверено"
    DISCREPANCY = "DISCREPANCY", "Расхождение"


class Priority(models.TextChoices):
    LOW = "LOW", "Низкий"
    NORMAL = "NORMAL", "Обычный"
    HIGH = "HIGH", "Высокий"
    URGENT = "URGENT", "Срочный"


class CloseMode(models.TextChoices):
    ACCOUNTANT_SELF = "ACCOUNTANT_SELF", "Бухгалтер в пределах лимита"
    CEO = "CEO", "Генеральный директор"


class PaymentRequest(CompanyScopedModel):
    number = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    initiator = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    responsible = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey("projects.Project", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    budget_item = models.CharField(max_length=24, choices=BudgetItem.choices, blank=True)
    expense_category = models.ForeignKey("expenses.ExpenseCategory", on_delete=models.PROTECT, related_name="+")
    supplier = models.ForeignKey("counterparties.Supplier", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    purpose = models.CharField(max_length=500)
    currency = models.CharField(max_length=3, default="TJS")
    requested_amount = MoneyField()
    approved_amount = MoneyField(null=True, blank=True)
    # Курс к TJS, зафиксированный при утверждении (для занятости бюджета и лимита закрытия).
    base_rate = RateField(default=Decimal("1"))
    due_date = models.DateField(null=True, blank=True)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    comment = models.TextField(blank=True)

    approval_status = models.CharField(max_length=12, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    payment_status = models.CharField(max_length=16, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    document_status = models.CharField(max_length=12, choices=DocumentStatus.choices, default=DocumentStatus.NONE)
    is_closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    close_mode = models.CharField(max_length=16, choices=CloseMode.choices, blank=True)
    funding_mode = models.CharField(max_length=16, blank=True)  # FUNDED / FUTURE_FUNDING (канон §6a)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    # Итоги под блокировкой строки заявки (в валюте заявки и в TJS). Источник — собственные операции заявки.
    paid_total = MoneyField(default=ZERO)        # оплаты (все)
    refunded_total = MoneyField(default=ZERO)    # возвраты поставщика
    recognized_total = MoneyField(default=ZERO)  # расход признан (за вычетом сторно)
    offset_total = MoneyField(default=ZERO)      # зачтено Дт 2010 / Кт 1210
    paid_base = MoneyField(default=ZERO)         # TJS: оплаты − возвраты
    recognized_base = MoneyField(default=ZERO)   # TJS: признанный расход
    prepaid_base = MoneyField(default=ZERO)      # TJS: сальдо 1210 по заявке
    payable_base = MoneyField(default=ZERO)      # TJS: сальдо 2010 по заявке
    has_over_limit = models.BooleanField(default=False)
    budget_overrun = models.BooleanField(default=False)
    # Запрос дополнительного утверждения (превышение утверждённой суммы, ТЗ п. 13): решение принимает CEO.
    additional_requested_amount = MoneyField(null=True, blank=True)
    additional_requested_by = models.ForeignKey(USER, null=True, on_delete=models.PROTECT, related_name="+")
    additional_requested_at = models.DateTimeField(null=True, blank=True)
    additional_request_reason = models.TextField(blank=True)
    # Ответственный сообщил, что документы приложены и готовы к проверке.
    verification_requested_at = models.DateTimeField(null=True, blank=True)
    verification_requested_by = models.ForeignKey(USER, null=True, on_delete=models.PROTECT, related_name="+")
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "requests_payment_request"
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="payment_request_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="payment_request_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(requested_amount__gt=0), name="payment_request_amount_positive"),
            models.CheckConstraint(
                condition=models.Q(paid_total__gte=0, refunded_total__gte=0, recognized_total__gte=0,
                                   offset_total__gte=0, refunded_total__lte=models.F("paid_total"),
                                   offset_total__lte=models.F("recognized_total")),
                name="payment_request_totals_sane"),
        ]
        indexes = [models.Index(fields=["company", "approval_status", "is_closed"]),
                   models.Index(fields=["company", "project", "budget_item"])]

    @property
    def paid_net(self) -> Decimal:
        return self.paid_total - self.refunded_total

    @property
    def prepaid(self) -> Decimal:
        """Сальдо 1210: оплачено без проверенных документов."""
        return self.paid_net - self.offset_total

    @property
    def payable(self) -> Decimal:
        """Сальдо 2010: расход признан, не оплачено."""
        return self.recognized_total - self.offset_total

    def __str__(self):
        return f"Заявка №{self.number}"


class PaymentRequestItem(CompanyScopedModel):
    request = models.ForeignKey(PaymentRequest, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=500)
    manufacturer = models.CharField(max_length=255, blank=True)
    model = models.CharField(max_length=255, blank=True)
    quantity = QuantityField()
    unit = models.CharField(max_length=32, blank=True)
    price = MoneyField()
    total = MoneyField()

    class Meta:
        db_table = "requests_payment_request_item"
        ordering = ["position"]


class ApprovalEvent(CompanyScopedModel):
    """История согласования. Неизменяема (триггер БД)."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=32)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    comment = models.TextField(blank=True)
    amount_before = MoneyField(null=True)
    amount_after = MoneyField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_approval_event"
        ordering = ["created_at", "id"]


class Payment(CompanyScopedModel):
    """Оплата по заявке: Дт 1210 / Кт денежный счёт. Расход не признаёт (решение №37). Неизменяема."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="payments")
    amount = MoneyField()
    currency = models.CharField(max_length=3)
    amount_base = MoneyField()
    money_account_id = models.UUIDField()
    source_kind = models.CharField(max_length=16)
    supplier_id = models.UUIDField()
    paid_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    paid_on = models.DateField()
    over_limit = models.BooleanField(default=False)
    violation_reason = models.TextField(blank=True)
    duplicate_confirmed = models.BooleanField(default=False)
    comment = models.TextField(blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_payment"
        constraints = [models.UniqueConstraint(fields=["company", "idempotency_key"], name="payment_idem_unique"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_amount_positive")]
        ordering = ["created_at", "id"]


class SupplierRefund(CompanyScopedModel):
    """Возврат денег поставщиком: Дт деньги (или 1100) / Кт 1210. Неизменяем."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="refunds")
    amount = MoneyField()
    currency = models.CharField(max_length=3)
    amount_base = MoneyField()
    money_account_id = models.UUIDField()
    target_kind = models.CharField(max_length=16)
    # Возврат, полученный подотчётным лицом, подлежит обязательной сдаче кассиру (ТЗ п. 15).
    must_return_to_cash = models.BooleanField(default=False)
    received_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    received_on = models.DateField()
    comment = models.TextField(blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    idempotency_key = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_supplier_refund"
        constraints = [models.UniqueConstraint(fields=["company", "idempotency_key"], name="refund_idem_unique"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="refund_amount_positive")]
        ordering = ["created_at", "id"]


class RequestDocument(CompanyScopedModel):
    """Реквизиты подтверждающего документа. Файл хранит модуль documents (ссылка document_id)."""

    document_id = models.UUIDField(null=True, blank=True)   # documents.Document (AGENT-01)
    file_sha256 = models.CharField(max_length=64, blank=True)
    doc_type = models.CharField(max_length=24, choices=DocType.choices)
    number = models.CharField(max_length=64, blank=True)
    document_date = models.DateField()
    supplier = models.ForeignKey("counterparties.Supplier", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    amount = MoneyField()
    currency = models.CharField(max_length=3)
    registered_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_document"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="request_document_amount_positive"),
        ]


# Документы, которые могут подтверждать получение товара или услуги.
# Договор, счёт и платёжное поручение расход не признают.
RECEIPT_DOC_TYPES = frozenset({
    DocType.WAYBILL, DocType.CASH_RECEIPT, DocType.SALES_RECEIPT, DocType.ACCEPTANCE_ACT, DocType.RECEIPT_SLIP,
    DocType.ACKNOWLEDGEMENT,
})


class VerificationStatus(models.TextChoices):
    PENDING_VERIFICATION = "PENDING_VERIFICATION", "На проверке"
    VERIFIED = "VERIFIED", "Проверен"
    DISCREPANCY = "DISCREPANCY", "Расхождение"
    REJECTED = "REJECTED", "Отклонён"


class DocumentAllocation(CompanyScopedModel):
    """Распределение суммы документа на заявку. Сумма распределений документа ≤ суммы документа."""

    document = models.ForeignKey(RequestDocument, on_delete=models.PROTECT, related_name="allocations")
    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="allocations")
    amount = MoneyField()
    # Подтверждает ли документ получение товара/услуги (тогда его проверка признаёт расход).
    # Чек может быть и только подтверждением оплаты — если получение подтверждает накладная или акт.
    confirms_receipt = models.BooleanField(default=False)
    received_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=VerificationStatus.choices,
                              default=VerificationStatus.PENDING_VERIFICATION)
    verified_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    verified_at = models.DateTimeField(null=True, blank=True)
    comment = models.TextField(blank=True)
    registered_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    idempotency_key = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_document_allocation"
        constraints = [
            models.UniqueConstraint(fields=["document", "request"], name="request_allocation_document_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="request_allocation_idem_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="request_allocation_amount_positive"),
        ]
        ordering = ["created_at", "id"]


class ExpenseRecognition(CompanyScopedModel):
    """Признание расхода по проверенному документу: Дт расход / Кт 2010. Одно на распределение. Неизменяемо."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="recognitions")
    allocation = models.OneToOneField(DocumentAllocation, on_delete=models.PROTECT, related_name="recognition")
    amount = MoneyField()
    currency = models.CharField(max_length=3)
    amount_base = MoneyField()
    account_code = models.CharField(max_length=8)
    fact_date = models.DateField()
    entry_date = models.DateField()
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    recognized_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_expense_recognition"
        ordering = ["created_at", "id"]


class SupplierOffset(CompanyScopedModel):
    """Автозачёт Дт 2010 / Кт 1210 в пределах заявки. Неизменяем."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="offsets")
    seq = models.PositiveIntegerField()
    amount = MoneyField()
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_supplier_offset"
        constraints = [models.UniqueConstraint(fields=["request", "seq"], name="supplier_offset_seq_unique")]


class ReversalKind(models.TextChoices):
    PAYMENT = "PAYMENT", "Оплата"
    REFUND = "REFUND", "Возврат поставщика"
    RECOGNITION = "RECOGNITION", "Признание расхода"


class OperationReversal(CompanyScopedModel):
    """Сторно операции заявки по утверждённой директором корректировке. Исходные строки (оплата, возврат,
    признание) неизменяемы; сторнированной считается операция, на которую есть запись здесь. Неизменяема."""

    request = models.ForeignKey(PaymentRequest, on_delete=models.PROTECT, related_name="reversals")
    kind = models.CharField(max_length=16, choices=ReversalKind.choices)
    payment = models.OneToOneField(Payment, null=True, on_delete=models.PROTECT, related_name="reversal")
    refund = models.OneToOneField(SupplierRefund, null=True, on_delete=models.PROTECT, related_name="reversal")
    recognition = models.OneToOneField(ExpenseRecognition, null=True, on_delete=models.PROTECT,
                                       related_name="reversal")
    amount = MoneyField()
    amount_base = MoneyField()
    original_entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    reversal_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    unoffset_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    unoffset_amount = MoneyField(default=ZERO)
    adjustment_id = models.UUIDField()
    reason = models.TextField()
    reversed_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "requests_operation_reversal"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="operation_reversal_amount_positive"),
            models.CheckConstraint(
                condition=(models.Q(kind="PAYMENT", payment__isnull=False, refund__isnull=True,
                                    recognition__isnull=True)
                           | models.Q(kind="REFUND", payment__isnull=True, refund__isnull=False,
                                      recognition__isnull=True)
                           | models.Q(kind="RECOGNITION", payment__isnull=True, refund__isnull=True,
                                      recognition__isnull=False)),
                name="operation_reversal_one_target"),
        ]
        ordering = ["created_at", "id"]

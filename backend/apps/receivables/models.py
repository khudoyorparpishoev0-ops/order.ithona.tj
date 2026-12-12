"""Поступления от заказчиков, приёмка работ, возвраты. Весь модуль — только для генерального директора:
строки помечены is_confidential и закрыты ограничительной политикой RLS."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel

USER = settings.AUTH_USER_MODEL
ZERO = Decimal("0.00")


class ReceiptKind(models.TextChoices):
    ADVANCE = "ADVANCE", "Аванс"
    PARTIAL = "PARTIAL", "Частичная оплата"
    STAGE = "STAGE", "Оплата по этапу"
    FINAL = "FINAL", "Окончательный расчёт"
    REFUND = "REFUND", "Возврат заказчику"


class _Base(CompanyScopedModel):
    customer = models.ForeignKey("counterparties.Customer", on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, related_name="+")
    contract = models.ForeignKey("projects.Contract", on_delete=models.PROTECT, related_name="+")
    amount = MoneyField()
    currency = models.CharField(max_length=3)
    amount_base = MoneyField()
    comment = models.TextField(blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    is_confidential = models.BooleanField(default=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        abstract = True


class CustomerReceipt(_Base):
    """Поступление: часть гасит дебиторку (Кт 1200), остальное — аванс (Кт 2020). Наличные — только на 1005."""

    number = models.BigIntegerField()
    stage = models.ForeignKey("projects.ContractStage", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")
    kind = models.CharField(max_length=8, choices=ReceiptKind.choices)
    method = models.CharField(max_length=8)  # CASH / NONCASH
    money_account_id = models.UUIDField()
    received_on = models.DateField()
    receivable_part = MoneyField(default=ZERO)
    receivable_base = MoneyField(default=ZERO)
    advance_part = MoneyField(default=ZERO)
    advance_base = MoneyField(default=ZERO)
    payment_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    advance_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "receivables_customer_receipt"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="receipt_idem_unique"),
            models.UniqueConstraint(fields=["company", "number"], name="receipt_number_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="receipt_amount_positive"),
            models.CheckConstraint(condition=models.Q(amount=models.F("receivable_part") + models.F("advance_part")),
                                   name="receipt_parts_sum"),
        ]
        ordering = ["-received_on", "-number"]


class WorkAcceptance(_Base):
    """Приёмка работ — единственный источник выручки 4010 (решение №3). Регистрирует директор."""

    number = models.BigIntegerField()
    stage = models.ForeignKey("projects.ContractStage", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")
    accepted_on = models.DateField()
    document_id = models.UUIDField(null=True, blank=True)  # акт выполненных работ (documents)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    offset_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    offset_amount = MoneyField(default=ZERO)        # зачтённый аванс (Дт 2020 / Кт 1200)
    offset_advance_base = MoneyField(default=ZERO)  # TJS со стороны 2020
    offset_receivable_base = MoneyField(default=ZERO)  # TJS со стороны 1200

    class Meta:
        db_table = "receivables_work_acceptance"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="acceptance_idem_unique"),
            models.UniqueConstraint(fields=["company", "number"], name="acceptance_number_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="acceptance_amount_positive"),
            models.CheckConstraint(condition=models.Q(offset_amount__lte=models.F("amount")),
                                   name="acceptance_offset_within_amount"),
        ]
        ordering = ["-accepted_on", "-number"]


class CustomerRefund(_Base):
    """Возврат аванса заказчику: Дт 2020 / Кт деньги, в пределах сальдо аванса по договору."""

    money_account_id = models.UUIDField()
    refunded_on = models.DateField()
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "receivables_customer_refund"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="customer_refund_idem_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="customer_refund_amount_positive"),
        ]
        ordering = ["-refunded_on"]


class AllocationTarget(models.TextChoices):
    RECEIVABLE = "RECEIVABLE", "Погашение дебиторской задолженности (Кт 1200)"
    ADVANCE = "ADVANCE", "Аванс (Кт 2020)"


class ReceiptAllocation(CompanyScopedModel):
    """Распределение поступления по договорам — решение CEO (№82): долг, аванс или частично; без автоматики.
    Сумма распределений = сумме поступления. Позиция договора считается по распределениям."""

    receipt = models.ForeignKey(CustomerReceipt, on_delete=models.PROTECT, related_name="allocations")
    contract = models.ForeignKey("projects.Contract", on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, related_name="+")
    work_acceptance = models.ForeignKey(WorkAcceptance, null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+")
    target = models.CharField(max_length=10, choices=AllocationTarget.choices)
    amount = MoneyField()
    amount_base = MoneyField()
    is_confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "receivables_receipt_allocation"
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="receipt_alloc_positive")]

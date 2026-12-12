"""Денежные займы (2040 основной долг, 2041 проценты). Модуль существует только для CEO.
Займы собственника (2050) ведутся в модуле director."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel, MoneyField

USER = settings.AUTH_USER_MODEL
ZERO = Decimal("0.00")


class LenderKind(models.TextChoices):
    BANK = "BANK"
    INDIVIDUAL = "INDIVIDUAL"
    COMPANY = "COMPANY"


class InterestMethod(models.TextChoices):
    NONE = "NONE"      # беспроцентный
    FIXED = "FIXED"    # фиксированная сумма за период начисления
    SIMPLE = "SIMPLE"  # остаток основного долга × годовая ставка × дни / 365


class OperationKind(models.TextChoices):
    DRAWDOWN = "DRAWDOWN"
    INTEREST_ACCRUAL = "INTEREST_ACCRUAL"
    PRINCIPAL_PAYMENT = "PRINCIPAL_PAYMENT"
    INTEREST_PAYMENT = "INTEREST_PAYMENT"


class Loan(CompanyScopedModel):
    number = models.BigIntegerField()
    lender = models.CharField(max_length=255)
    lender_kind = models.CharField(max_length=12, choices=LenderKind.choices)
    contract_number = models.CharField(max_length=64, blank=True)
    principal = MoneyField()  # сумма по договору: получить можно не больше
    currency = models.CharField(max_length=3, default="TJS")
    interest_method = models.CharField(max_length=8, choices=InterestMethod.choices, default=InterestMethod.NONE)
    interest_rate = models.DecimalField(max_digits=9, decimal_places=4, default=Decimal("0"))  # % годовых
    fixed_interest = MoneyField(default=ZERO)  # для FIXED: сумма за период
    issued_at = models.DateField()
    due_date = models.DateField()
    # Итоги под блокировкой строки займа; сверяются с сальдо 2040/2041 по loan_id.
    drawn_total = MoneyField(default=ZERO)
    principal_repaid = MoneyField(default=ZERO)
    interest_accrued = MoneyField(default=ZERO)
    interest_paid = MoneyField(default=ZERO)
    principal_base = MoneyField(default=ZERO)  # сальдо 2040 в TJS
    interest_base = MoneyField(default=ZERO)   # сальдо 2041 в TJS
    accrued_to = models.DateField(null=True, blank=True)  # по какую дату начислены проценты
    comment = models.TextField(blank=True)
    is_confidential = models.BooleanField(default=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "loans_loan"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="loan_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="loan_idem_unique",
                                    condition=models.Q(idempotency_key__isnull=False)),
            models.CheckConstraint(condition=models.Q(principal__gt=0), name="loan_principal_positive"),
            models.CheckConstraint(condition=models.Q(drawn_total__lte=models.F("principal")),
                                   name="loan_drawn_within_principal"),
            models.CheckConstraint(condition=models.Q(principal_repaid__lte=models.F("drawn_total")),
                                   name="loan_repaid_within_drawn"),
            models.CheckConstraint(condition=models.Q(interest_paid__lte=models.F("interest_accrued")),
                                   name="loan_interest_paid_within_accrued"),
        ]

    @property
    def outstanding_principal(self) -> Decimal:
        return self.drawn_total - self.principal_repaid

    @property
    def interest_due(self) -> Decimal:
        return self.interest_accrued - self.interest_paid


class LoanScheduleLine(CompanyScopedModel):
    """Плановый платёж по договору займа (для платёжного календаря и просрочки)."""

    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="schedule")
    due_date = models.DateField()
    principal = MoneyField(default=ZERO)
    interest = MoneyField(default=ZERO)
    is_confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "loans_schedule_line"
        ordering = ["due_date", "id"]


class LoanOperation(CompanyScopedModel):
    """Фактическая операция по займу. Неизменяема (триггер БД)."""

    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, related_name="operations")
    kind = models.CharField(max_length=20, choices=OperationKind.choices)
    amount = MoneyField()
    amount_base = MoneyField()
    op_date = models.DateField()
    period_from = models.DateField(null=True, blank=True)  # для начисления процентов
    money_account_id = models.UUIDField(null=True, blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    comment = models.TextField(blank=True)
    is_confidential = models.BooleanField(default=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    batch_key = models.CharField(max_length=128)

    class Meta:
        db_table = "loans_operation"
        ordering = ["op_date", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "batch_key", "kind"], name="loan_operation_idem_unique"),
            # Проценты за один и тот же день дважды не начисляются.
            models.UniqueConstraint(fields=["loan", "op_date"], name="loan_accrual_date_unique",
                                    condition=models.Q(kind="INTEREST_ACCRUAL")),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="loan_operation_amount_positive"),
        ]

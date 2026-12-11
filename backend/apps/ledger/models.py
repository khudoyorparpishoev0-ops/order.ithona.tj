from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField, RateField
from apps.core.models import CompanyScopedModel


class AccountType(models.TextChoices):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"


class Account(CompanyScopedModel):
    code = models.CharField(max_length=8)
    name = models.CharField(max_length=255)
    type = models.CharField(max_length=16, choices=AccountType.choices)
    is_confidential = models.BooleanField(default=False)
    is_money = models.BooleanField(default=False)

    class Meta:
        db_table = "ledger_account"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="ledger_account_code_unique")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.name}"


class EntryStatus(models.TextChoices):
    POSTED = "POSTED"
    REVERSED = "REVERSED"


class DocConfirmation(models.TextChoices):
    CONFIRMED = "CONFIRMED"
    UNCONFIRMED = "UNCONFIRMED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class JournalEntry(CompanyScopedModel):
    number = models.BigIntegerField()
    # Строки проводки записаны и «запечатаны»: после этого БД не принимает новых строк (триггер, D-15).
    lines_sealed = models.BooleanField(default=False)
    fiscal_year = models.PositiveIntegerField()
    entry_date = models.DateField()
    fact_date = models.DateField(null=True, blank=True)
    posted_at = models.DateTimeField(auto_now_add=True)
    operation_type = models.CharField(max_length=40)
    status = models.CharField(max_length=10, choices=EntryStatus.choices, default=EntryStatus.POSTED)
    reversal_of = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")
    reversed_by = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")
    source_type = models.CharField(max_length=64, blank=True)
    source_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=200)
    fingerprint = models.CharField(max_length=64)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    adjustment_id = models.UUIDField(null=True, blank=True)
    is_confidential = models.BooleanField(default=False)
    is_historical = models.BooleanField(default=False)
    doc_confirmation = models.CharField(
        max_length=16, choices=DocConfirmation.choices, default=DocConfirmation.NOT_APPLICABLE
    )
    import_batch_id = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "ledger_journal_entry"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="ledger_entry_idem_unique"),
            models.UniqueConstraint(fields=["company", "fiscal_year", "number"], name="ledger_entry_number_unique"),
        ]
        indexes = [
            models.Index(fields=["company", "entry_date"]),
            models.Index(fields=["company", "source_type", "source_id"]),
            models.Index(fields=["company", "operation_type"]),
        ]

    def __str__(self):
        return f"{self.fiscal_year}/{self.number} {self.operation_type}"


class Side(models.TextChoices):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class EntryLine(CompanyScopedModel):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    account_code = models.CharField(max_length=8)  # денормализация для отчётов и RLS-независимых выборок
    side = models.CharField(max_length=6, choices=Side.choices)
    currency = models.CharField(max_length=3)
    amount = MoneyField()
    fx_rate = RateField()
    fx_rate_source = models.CharField(max_length=16, blank=True)
    fx_rate_date = models.DateField(null=True, blank=True)
    amount_base = MoneyField()
    entry_date = models.DateField()  # копия даты проводки: остатки на дату без соединения
    is_confidential = models.BooleanField(default=False)
    money_account_id = models.UUIDField(null=True, blank=True)
    employee_id = models.UUIDField(null=True, blank=True)
    counterparty_id = models.UUIDField(null=True, blank=True)
    project_id = models.UUIDField(null=True, blank=True)
    budget_item = models.CharField(max_length=24, blank=True)
    expense_category_id = models.UUIDField(null=True, blank=True)
    payment_request_id = models.UUIDField(null=True, blank=True)
    loan_id = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "ledger_entry_line"
        constraints = [
            models.UniqueConstraint(fields=["entry", "line_no"], name="ledger_line_no_unique"),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0) & models.Q(amount_base__gte=0), name="ledger_line_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0) | models.Q(amount_base__gt=0), name="ledger_line_not_empty"
            ),
            models.CheckConstraint(condition=models.Q(fx_rate__gt=0), name="ledger_line_rate_positive"),
        ]
        indexes = [
            models.Index(fields=["company", "account_code", "entry_date"]),
            models.Index(fields=["company", "money_account_id", "entry_date"]),
            models.Index(fields=["company", "payment_request_id"]),
            models.Index(fields=["company", "project_id"]),
            models.Index(fields=["company", "counterparty_id"]),
        ]

    def __str__(self):
        return f"{self.side} {self.account_code} {self.amount} {self.currency}"


class PeriodType(models.TextChoices):
    DAY = "DAY"
    MONTH = "MONTH"
    YEAR = "YEAR"


class PeriodStatus(models.TextChoices):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    REOPENED = "REOPENED"


class FiscalPeriod(CompanyScopedModel):
    """Строка появляется при первом закрытии. Отсутствие строки = период открыт."""

    period_type = models.CharField(max_length=5, choices=PeriodType.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=8, choices=PeriodStatus.choices, default=PeriodStatus.OPEN)
    money_account_id = models.UUIDField(null=True, blank=True)  # только для DAY
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    closed_at = models.DateTimeField(null=True)
    reopened_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    reopened_at = models.DateTimeField(null=True)
    reopen_reason = models.TextField(blank=True)

    class Meta:
        db_table = "ledger_fiscal_period"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "period_type", "start_date"],
                condition=models.Q(money_account_id__isnull=True),
                name="ledger_period_unique",
            ),
            models.UniqueConstraint(
                fields=["company", "period_type", "start_date", "money_account_id"],
                condition=models.Q(money_account_id__isnull=False),
                name="ledger_period_account_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")), name="ledger_period_dates"
            ),
        ]

    def __str__(self):
        return f"{self.period_type} {self.start_date}–{self.end_date} {self.status}"


class OpeningMode(models.TextChoices):
    PROVISIONAL = "PROVISIONAL"
    HISTORICAL = "HISTORICAL"
    FINAL_NO_HISTORY = "FINAL_NO_HISTORY"


class OpeningSource(CompanyScopedModel):
    """Единственный источник остатков на 01.01.2027 (канон §9.3): одна строка на компанию."""

    mode = models.CharField(max_length=20, choices=OpeningMode.choices)
    provisional_entry = models.ForeignKey(JournalEntry, null=True, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    switch_key = models.CharField(max_length=200, blank=True)
    import_batch_id = models.UUIDField(null=True, blank=True)
    switched_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    switched_at = models.DateTimeField(null=True)
    reason = models.TextField(blank=True)

    class Meta:
        db_table = "ledger_opening_source"
        constraints = [models.UniqueConstraint(fields=["company"], name="ledger_opening_source_single")]

    def __str__(self):
        return f"{self.company_id}: {self.mode}"


class HistoryActualBalance(CompanyScopedModel):
    """Фактический остаток статьи на дату сверки истории (31.12.2026), введённый директором: касса, банк,
    подотчёт, дебиторка, кредиторка. Сам по себе учёт не меняет — расхождение закрывает только явная проводка
    HISTORY_RECONCILIATION, утверждённая директором (канон §9.3). Сумма — в естественном знаке счёта."""

    as_of = models.DateField()
    account_code = models.CharField(max_length=8)
    currency = models.CharField(max_length=3, default="TJS")
    money_account_id = models.UUIDField(null=True, blank=True)
    counterparty_id = models.UUIDField(null=True, blank=True)
    employee_id = models.UUIDField(null=True, blank=True)
    amount = MoneyField()
    note = models.TextField(blank=True)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    is_confidential = models.BooleanField(default=True)  # сверка истории существует только для директора

    class Meta:
        db_table = "ledger_history_actual_balance"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "as_of", "account_code", "currency", "money_account_id", "counterparty_id",
                        "employee_id"],
                nulls_distinct=False, name="ledger_history_actual_unique"),
        ]

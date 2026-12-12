"""Зарплата: сотрудники, история ставок, табели, ведомости, авансы и выплаты.

Начисление (утверждение ведомости директором) и выплата — разные операции и разные проводки:
начисление Дт 5020/6020 / Кт 2030, выплата Дт 2030 / Кт деньги, аванс до начисления Дт 1220 / Кт деньги.
Зарплата генерального директора сюда не входит (модуль `director`)."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel

USER = settings.AUTH_USER_MODEL
ZERO = Decimal("0.00")


class PayScheme(models.TextChoices):
    FIXED_MONTHLY = "FIXED_MONTHLY", "Фиксированный месячный оклад"
    DAILY_RATE = "DAILY_RATE", "Дневная ставка"
    PIECEWORK = "PIECEWORK", "Оплата за объём работ"
    COMBINED = "COMBINED", "Комбинированная оплата"


class Department(models.TextChoices):
    OFFICE = "OFFICE", "Офис"
    PRODUCTION = "PRODUCTION", "Производство"


class Employee(CompanyScopedModel):
    full_name = models.CharField(max_length=255)
    position = models.CharField(max_length=255, blank=True)
    department = models.CharField(max_length=12, choices=Department.choices)
    pay_scheme = models.CharField(max_length=16, choices=PayScheme.choices)
    user = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    # Сотрудник, чьи ставки и начисления видит только директор (руководство). Строгий вариант открытого вопроса.
    is_confidential = models.BooleanField(default=False)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "payroll_employee"
        ordering = ["full_name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="payroll_employee_idem_unique"),
            models.UniqueConstraint(fields=["company", "user"], name="payroll_employee_user_unique",
                                    condition=models.Q(user__isnull=False)),
        ]


class EmployeeRate(CompanyScopedModel):
    """Ставка с даты: оклад в месяц (FIXED_MONTHLY) или ставка за день (DAILY_RATE). История неизменяема."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="rates")
    valid_from = models.DateField()
    amount = MoneyField()
    is_confidential = models.BooleanField(default=False)
    set_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_employee_rate"
        ordering = ["-valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["company", "employee", "valid_from"], name="payroll_rate_date_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payroll_rate_positive"),
        ]


class TimesheetStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    SUBMITTED = "SUBMITTED", "Передан бухгалтеру"
    ACCEPTED = "ACCEPTED", "Принят к расчёту"
    RETURNED = "RETURNED", "Возвращён на исправление"


class Timesheet(CompanyScopedModel):
    period = models.DateField()  # первый день месяца
    status = models.CharField(max_length=12, choices=TimesheetStatus.choices, default=TimesheetStatus.DRAFT)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    accepted_at = models.DateTimeField(null=True, blank=True)
    return_comment = models.TextField(blank=True)
    sheet = models.ForeignKey("PayrollSheet", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "payroll_timesheet"
        ordering = ["-period", "-created_at"]
        constraints = [models.UniqueConstraint(fields=["company", "idempotency_key"], name="payroll_ts_idem_unique")]


class TimesheetLine(CompanyScopedModel):
    timesheet = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    work_date = models.DateField()
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, related_name="+")
    days = models.DecimalField(max_digits=4, decimal_places=2)

    class Meta:
        db_table = "payroll_timesheet_line"
        ordering = ["work_date", "employee_id"]
        constraints = [
            models.UniqueConstraint(fields=["timesheet", "employee", "work_date", "project"],
                                    name="payroll_ts_line_unique"),
            models.CheckConstraint(condition=models.Q(days__gt=0, days__lte=1), name="payroll_ts_days_range"),
        ]


class SheetStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    SUBMITTED = "SUBMITTED", "На утверждении"
    APPROVED = "APPROVED", "Утверждена (начислено)"
    PARTIALLY_PAID = "PARTIALLY_PAID", "Выплачена частично"
    PAID = "PAID", "Выплачена"


class PayrollSheet(CompanyScopedModel):
    number = models.BigIntegerField()
    period = models.DateField()  # первый день месяца
    scope = models.CharField(max_length=12, choices=Department.choices)
    status = models.CharField(max_length=16, choices=SheetStatus.choices, default=SheetStatus.DRAFT)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    return_comment = models.TextField(blank=True)
    accrual_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    bonus_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    deduction_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    offset_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    budget_overrun = models.BooleanField(default=False)
    # Номер круга начисления: растёт при отмене начисления корректировкой, входит в ключи проводок.
    accrual_round = models.PositiveIntegerField(default=0)
    # Решение №83: ведомость, сформированная до окончания месяца, — предварительная (не начисление, проводок нет);
    # окончательно утверждается после окончания периода и принятия табелей, по пересчитанным данным.
    is_preliminary = models.BooleanField(default=False)
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "payroll_sheet"
        ordering = ["-period", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="payroll_sheet_number_unique"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="payroll_sheet_idem_unique"),
        ]


class DeductionKind(models.TextChoices):
    THIRD_PARTY = "THIRD_PARTY", "Удержание в пользу третьих лиц (2070)"
    OTHER = "OTHER", "Прочее удержание (4020)"


class PayrollLine(CompanyScopedModel):
    sheet = models.ForeignKey(PayrollSheet, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    period = models.DateField()
    pay_scheme = models.CharField(max_length=16)
    days = models.DecimalField(max_digits=6, decimal_places=2, default=ZERO)
    accrued = MoneyField(default=ZERO)         # начислено по окладу / табелю
    bonus = MoneyField(default=ZERO)
    deduction = MoneyField(default=ZERO)       # утверждённое удержание
    deduction_kind = models.CharField(max_length=12, choices=DeductionKind.choices, blank=True)
    deduction_reason = models.CharField(max_length=255, blank=True)
    advance_offset = MoneyField(default=ZERO)  # зачтён аванс 1220
    withheld = MoneyField(default=ZERO)        # №84: утверждённое CEO удержание долга по подотчёту (Кт 1100)
    paid = MoneyField(default=ZERO)
    is_confidential = models.BooleanField(default=False)

    class Meta:
        db_table = "payroll_sheet_line"
        ordering = ["employee_id"]
        constraints = [
            # Одна строка на сотрудника за месяц во всех ведомостях — защита от повторного начисления.
            models.UniqueConstraint(fields=["company", "employee", "period"], name="payroll_line_period_unique"),
            models.CheckConstraint(
                condition=models.Q(accrued__gte=0, bonus__gte=0, deduction__gte=0, advance_offset__gte=0,
                                   withheld__gte=0, paid__gte=0),
                name="payroll_line_non_negative"),
            # Выплата и удержания не могут превысить начисленное — защита от повторной выплаты на уровне БД.
            models.CheckConstraint(
                condition=models.Q(accrued__gte=models.F("deduction") + models.F("advance_offset")
                                   + models.F("withheld") + models.F("paid") - models.F("bonus")),
                name="payroll_line_not_overpaid"),
        ]

    @property
    def to_pay(self) -> Decimal:
        """К выплате после удержаний и зачёта аванса."""
        return self.accrued + self.bonus - self.deduction - self.advance_offset - self.withheld

    @property
    def debt(self) -> Decimal:
        """Задолженность по зарплате (сальдо 2030 по строке)."""
        return self.to_pay - self.paid


class PayrollLineProject(CompanyScopedModel):
    """Распределение начисления производственного сотрудника по объектам (по табелю)."""

    line = models.ForeignKey(PayrollLine, on_delete=models.CASCADE, related_name="projects")
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, related_name="+")
    days = models.DecimalField(max_digits=6, decimal_places=2)
    amount = MoneyField()
    is_confidential = models.BooleanField(default=False)

    class Meta:
        db_table = "payroll_sheet_line_project"
        constraints = [models.UniqueConstraint(fields=["line", "project"], name="payroll_line_project_unique")]


class PayrollAdvance(CompanyScopedModel):
    """Аванс по зарплате до начисления: Дт 1220 / Кт деньги. Не расход."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="advances")
    amount = MoneyField()
    offset_total = MoneyField(default=ZERO)
    money_account_id = models.UUIDField()
    paid_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    paid_on = models.DateField()
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    comment = models.CharField(max_length=255, blank=True)
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "payroll_advance"
        ordering = ["paid_on", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="payroll_advance_idem_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0, offset_total__gte=0,
                                                      offset_total__lte=models.F("amount")),
                                   name="payroll_advance_sane"),
        ]


class PayrollPayout(CompanyScopedModel):
    """Выплата по строке ведомости (в т. ч. частичная): Дт 2030 / Кт деньги. Неизменяема."""

    sheet = models.ForeignKey(PayrollSheet, on_delete=models.PROTECT, related_name="payouts")
    line = models.ForeignKey(PayrollLine, on_delete=models.PROTECT, related_name="payouts")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    amount = MoneyField()
    money_account_id = models.UUIDField()
    paid_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    paid_on = models.DateField()
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    batch_key = models.CharField(max_length=128)
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_payout"
        ordering = ["paid_on", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "batch_key", "line"], name="payroll_payout_idem_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payroll_payout_positive"),
        ]


class PayrollPayoutReversal(CompanyScopedModel):
    """Сторно выплаты по утверждённой корректировке. Сама выплата неизменяема; строка фиксирует её отмену."""

    payout = models.OneToOneField(PayrollPayout, on_delete=models.PROTECT, related_name="reversal")
    reversal_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    adjustment_id = models.UUIDField()
    reason = models.TextField()
    reversed_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_payout_reversal"


class PayrollAccrualReversal(CompanyScopedModel):
    """Отмена начисления ведомости по утверждённой корректировке: сторно начисления, премий, удержаний и зачёта
    авансов одной транзакцией; ведомость возвращается в черновик."""

    sheet = models.ForeignKey(PayrollSheet, on_delete=models.PROTECT, related_name="accrual_reversals")
    accrual_round = models.PositiveIntegerField()
    adjustment_id = models.UUIDField()
    reason = models.TextField()
    reversed_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_accrual_reversal"
        constraints = [models.UniqueConstraint(fields=["sheet", "accrual_round"],
                                               name="payroll_accrual_reversal_round_unique")]


class TimesheetImport(CompanyScopedModel):
    """Импорт табеля из Excel: один файл (по содержимому) — один табель; повторная загрузка не создаёт дубль."""

    timesheet = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="imports")
    file_sha256 = models.CharField(max_length=64)
    file_name = models.CharField(max_length=255, blank=True)
    rows = models.PositiveIntegerField()
    imported_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_timesheet_import"
        constraints = [models.UniqueConstraint(fields=["company", "file_sha256"],
                                               name="payroll_ts_import_file_unique")]


class PayrollSheetEvent(CompanyScopedModel):
    """История изменений и утверждений ведомости (№83). Видна тем же ролям, что и ведомость; неизменяема."""

    sheet = models.ForeignKey(PayrollSheet, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=64)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    data = models.JSONField(default=dict)
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_sheet_event"
        ordering = ["created_at", "id"]


class PayrollSettings(CompanyScopedModel):
    """Настройки зарплаты компании. Меняет только CEO (и в БД), изменение — в журнале аудита.
    `withholding_limit_percent` — законодательный предел удержания из зарплаты, % от начисленного за месяц.
    Значение вводит CEO после юридической проверки норм РТ; пока не задано, удержание недоступно (№84)."""

    withholding_limit_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    updated_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payroll_settings"
        constraints = [
            models.UniqueConstraint(fields=["company"], name="payroll_settings_one_per_company"),
            models.CheckConstraint(condition=models.Q(withholding_limit_percent__isnull=True)
                                   | models.Q(withholding_limit_percent__gt=0, withholding_limit_percent__lte=100),
                                   name="payroll_withholding_limit_range"),
        ]


class WithholdingStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Запрошено"
    APPROVED = "APPROVED", "Утверждено и проведено"
    REJECTED = "REJECTED", "Отклонено"
    REVERSED = "REVERSED", "Сторнировано"


class PayrollWithholding(CompanyScopedModel):
    """Удержание долга по подотчёту из зарплаты (№84): только индивидуальным решением CEO, с основанием и
    документом. Одна проводка Дт 2030 / Кт 1100 гасит и задолженность по зарплате, и долг по подотчёту."""

    sheet = models.ForeignKey(PayrollSheet, on_delete=models.PROTECT, related_name="withholdings")
    line = models.ForeignKey(PayrollLine, on_delete=models.PROTECT, related_name="withholdings")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    payment_request = models.ForeignKey("requests.PaymentRequest", on_delete=models.PROTECT, related_name="+")
    money_account_id = models.UUIDField()  # подотчётный счёт сотрудника (1100)
    amount = MoneyField()
    basis = models.TextField()
    file_ids = models.JSONField(default=list)
    file_hashes = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=WithholdingStatus.choices, default=WithholdingStatus.REQUESTED)
    requested_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_comment = models.TextField(blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    reversal_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=128)

    class Meta:
        db_table = "payroll_withholding"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="payroll_withholding_idem_unique"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payroll_withholding_positive"),
        ]

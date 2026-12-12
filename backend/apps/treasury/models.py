from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.fields import MoneyField, RateField
from apps.core.models import CompanyScopedModel

USER = settings.AUTH_USER_MODEL


class AccountKind(models.TextChoices):
    CEO_ON_HAND = "CEO_ON_HAND"
    HOME_CASH = "HOME_CASH"
    OFFICE_CASH = "OFFICE_CASH"
    BANK = "BANK"
    TRANSIT = "TRANSIT"
    ACCOUNTABLE = "ACCOUNTABLE"


LEDGER_CODE = {
    AccountKind.CEO_ON_HAND: "1005", AccountKind.HOME_CASH: "1010", AccountKind.OFFICE_CASH: "1020",
    AccountKind.BANK: "1030", AccountKind.TRANSIT: "1040", AccountKind.ACCOUNTABLE: "1100",
}
CONFIDENTIAL_KINDS = (AccountKind.CEO_ON_HAND, AccountKind.HOME_CASH)
# Денежный фонд компании для резервов и свободных средств (решение №6): 1005 + 1010 + 1020 + 1030
FUND_KINDS = (AccountKind.CEO_ON_HAND, AccountKind.HOME_CASH, AccountKind.OFFICE_CASH, AccountKind.BANK)


class MoneyAccount(CompanyScopedModel):
    kind = models.CharField(max_length=16, choices=AccountKind.choices)
    name = models.CharField(max_length=255)
    currency = models.CharField(max_length=3)
    ledger_code = models.CharField(max_length=8)
    responsible_user = models.ForeignKey(USER, null=True, on_delete=models.PROTECT, related_name="+")
    employee_id = models.UUIDField(null=True, blank=True)
    is_confidential = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    last_reconciled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "treasury_money_account"
        constraints = [
            models.CheckConstraint(
                condition=(Q(kind__in=CONFIDENTIAL_KINDS) & Q(is_confidential=True))
                | (~Q(kind__in=CONFIDENTIAL_KINDS) & Q(is_confidential=False)),
                name="money_account_confidential_by_kind",
            ),
            models.UniqueConstraint(fields=["company", "currency"], condition=Q(kind="TRANSIT"),
                                    name="money_account_transit_unique"),
            models.UniqueConstraint(fields=["company", "currency"], condition=Q(kind="CEO_ON_HAND"),
                                    name="money_account_ceo_on_hand_unique"),
            models.UniqueConstraint(fields=["company", "employee_id", "currency"], condition=Q(kind="ACCOUNTABLE"),
                                    name="money_account_accountable_unique"),
            models.CheckConstraint(condition=~Q(kind="ACCOUNTABLE") | Q(employee_id__isnull=False),
                                   name="money_account_accountable_employee"),
        ]

    def __str__(self):
        return f"{self.kind} {self.currency}"


class MoneyAccountBalance(CompanyScopedModel):
    """Кэш остатка. Изменяется только хуком проводки под блокировкой счёта."""

    money_account = models.OneToOneField(MoneyAccount, on_delete=models.PROTECT, related_name="balance_row")
    balance = MoneyField(default=Decimal("0.00"))
    balance_base = MoneyField(default=Decimal("0.00"))
    updated_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)

    class Meta:
        db_table = "treasury_money_account_balance"
        constraints = [models.CheckConstraint(condition=Q(balance__gte=0), name="money_account_balance_non_negative")]

    def __str__(self):
        return f"balance:{self.money_account_id}"


class TransferStatus(models.TextChoices):
    CREATED = "CREATED"
    SENT = "SENT"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    RECEIVED = "RECEIVED"
    DISCREPANCY = "DISCREPANCY"
    CANCELLED = "CANCELLED"


class TransferKind(models.TextChoices):
    REGULAR = "REGULAR"
    ADVANCE_ISSUE = "ADVANCE_ISSUE"
    ADVANCE_RETURN = "ADVANCE_RETURN"
    INSTANT = "INSTANT"


class Transfer(CompanyScopedModel):
    number = models.BigIntegerField()
    kind = models.CharField(max_length=16, choices=TransferKind.choices, default=TransferKind.REGULAR)
    # D-17: счёт конфиденциальной стороны (1005 / домашняя касса) в строке передачи не хранится — он лежит
    # в TransferHiddenSide, видимой только CEO. Читать стороны нужно через source_account_id / target_account_id.
    from_account = models.ForeignKey(MoneyAccount, null=True, on_delete=models.PROTECT, related_name="+")
    # Пусто также, пока получатель — директор и он ещё не выбрал счёт зачисления (to_ceo).
    to_account = models.ForeignKey(MoneyAccount, null=True, on_delete=models.PROTECT, related_name="+")
    to_ceo = models.BooleanField(default=False)
    from_confidential = models.BooleanField(default=False)
    to_confidential = models.BooleanField(default=False)
    currency = models.CharField(max_length=3)
    amount = MoneyField()
    amount_base = MoneyField(null=True)
    received_amount = MoneyField(null=True)
    purpose = models.CharField(max_length=500)
    comment = models.TextField(blank=True)
    status = models.CharField(max_length=24, choices=TransferStatus.choices, default=TransferStatus.CREATED)
    sender = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    receiver = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True)
    confirmed_at = models.DateTimeField(null=True)
    payment_request_id = models.UUIDField(null=True, blank=True)
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=200)
    send_key = models.CharField(max_length=200, blank=True)
    confirm_key = models.CharField(max_length=200, blank=True)
    send_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    receive_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    discrepancy_resolution = models.CharField(max_length=10, blank=True)  # RETURN / LOSS
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "treasury_transfer"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="transfer_idem_unique"),
            models.UniqueConstraint(fields=["company", "number"], name="transfer_number_unique"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="transfer_amount_positive"),
            models.CheckConstraint(
                condition=Q(received_amount__isnull=True) | (Q(received_amount__gte=0)
                                                             & Q(received_amount__lte=models.F("amount"))),
                name="transfer_received_within_amount",
            ),
        ]
        indexes = [models.Index(fields=["company", "status"]), models.Index(fields=["company", "payment_request_id"])]

    def __str__(self):
        return f"transfer {self.number} {self.status}"

    def _hidden_side(self):
        if not hasattr(self, "_hidden_cache"):
            self._hidden_cache = (TransferHiddenSide.unscoped.filter(transfer_id=self.pk).first()
                                  if (self.from_confidential or self.to_confidential) else None)
        return self._hidden_cache

    @property
    def source_account_id(self):
        """Счёт-отправитель с учётом скрытой стороны. Для роли, отличной от CEO, скрытая сторона — None."""
        if self.from_account_id is not None:
            return self.from_account_id
        hidden = self._hidden_side()
        return hidden.from_account_id if hidden else None

    @property
    def target_account_id(self):
        if self.to_account_id is not None:
            return self.to_account_id
        hidden = self._hidden_side()
        return hidden.to_account_id if hidden else None

    def set_sides(self, src, dst):
        """Записывает стороны: открытые — в строку передачи, конфиденциальные — в скрытую таблицу (только CEO)."""
        self.from_account = None if (src is not None and src.is_confidential) else src
        self.to_account = None if (dst is not None and dst.is_confidential) else dst
        self.from_confidential = bool(src is not None and src.is_confidential)
        if dst is not None:
            self.to_confidential = bool(dst.is_confidential)
        self._pending_hidden = (src.pk if self.from_confidential else None,
                                dst.pk if (dst is not None and dst.is_confidential) else None)

    def save_hidden_side(self):
        """Вызывается после сохранения передачи; выполняется только в контексте CEO (политика БД)."""
        src_id, dst_id = getattr(self, "_pending_hidden", (None, None))
        if src_id is None and dst_id is None:
            return
        row = TransferHiddenSide.unscoped.filter(transfer_id=self.pk).first()
        if row is None:
            row = TransferHiddenSide(company_id=self.company_id, transfer_id=self.pk)
        if src_id is not None:
            row.from_account_id = src_id
        if dst_id is not None:
            row.to_account_id = dst_id
        row.save()
        self._hidden_cache = row


class TransferHiddenSide(CompanyScopedModel):
    """Счета конфиденциальной стороны передачи. RLS: строки существуют только для CEO (D-17)."""

    transfer = models.OneToOneField(Transfer, on_delete=models.PROTECT, related_name="+")
    from_account = models.ForeignKey(MoneyAccount, null=True, on_delete=models.PROTECT, related_name="+")
    to_account = models.ForeignKey(MoneyAccount, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "treasury_transfer_hidden_side"


class FundingMode(models.TextChoices):
    FUNDED = "FUNDED"
    FUTURE_FUNDING = "FUTURE_FUNDING"


class ReservationStatus(models.TextChoices):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"


class Reservation(CompanyScopedModel):
    """Резерв под заявку по фонду валюты компании (решение №6). Не проводка: денежный остаток не меняется."""

    payment_request_id = models.UUIDField()
    currency = models.CharField(max_length=3)
    initial_amount = MoneyField()
    amount = MoneyField()  # текущий неизрасходованный резерв
    funding_mode = models.CharField(max_length=16, choices=FundingMode.choices)
    status = models.CharField(max_length=10, choices=ReservationStatus.choices, default=ReservationStatus.ACTIVE)
    money_account_id = models.UUIDField(null=True, blank=True)  # справочно
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    released_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "treasury_reservation"
        constraints = [
            models.UniqueConstraint(fields=["company", "payment_request_id"], condition=Q(status="ACTIVE"),
                                    name="reservation_one_active_per_request"),
            models.CheckConstraint(condition=Q(amount__gte=0) & Q(amount__lte=models.F("initial_amount")),
                                   name="reservation_amount_bounds"),
        ]

    def __str__(self):
        return f"reservation {self.payment_request_id} {self.amount} {self.currency}"


class ReservationEvent(CompanyScopedModel):
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, related_name="events")
    delta = MoneyField()
    reason = models.CharField(max_length=255)
    entry_id = models.UUIDField(null=True, blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "treasury_reservation_event"

    def __str__(self):
        return f"{self.reservation_id} {self.delta}"


class ReconciliationStatus(models.TextChoices):
    OPEN = "OPEN"
    MATCHED = "MATCHED"
    DISCREPANCY = "DISCREPANCY"


class CashReconciliation(CompanyScopedModel):
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="+")
    day = models.DateField()
    opening = MoneyField()
    received = MoneyField()
    issued = MoneyField()
    paid = MoneyField()
    returned = MoneyField()
    fx_in = MoneyField()
    fx_out = MoneyField()
    other_in = MoneyField(default=Decimal("0.00"))
    other_out = MoneyField(default=Decimal("0.00"))
    calculated = MoneyField()
    actual = MoneyField()
    difference = MoneyField()  # actual − calculated; остаток по расхождению НЕ исправляется автоматически
    explanation = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=ReconciliationStatus.choices)
    confirmed_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=200)

    class Meta:
        db_table = "treasury_cash_reconciliation"
        constraints = [
            models.UniqueConstraint(fields=["money_account", "day"], name="cash_reconciliation_one_per_day"),
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="cash_reconciliation_idem_unique"),
        ]

    def __str__(self):
        return f"{self.money_account_id} {self.day} {self.status}"


class ReconciliationNote(CompanyScopedModel):
    """Объяснение расхождения сверки. Сама сверка неизменяема, объяснения только добавляются."""

    reconciliation = models.ForeignKey(CashReconciliation, on_delete=models.PROTECT, related_name="notes")
    text = models.TextField()
    author = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    is_confidential = models.BooleanField(default=False)

    class Meta:
        db_table = "treasury_reconciliation_note"
        ordering = ["created_at"]
        constraints = [models.CheckConstraint(condition=~Q(text=""), name="reconciliation_note_text_required")]

    def __str__(self):
        return f"note {self.reconciliation_id}"


class FxExchange(CompanyScopedModel):
    from_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="+")
    to_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="+")
    amount_from = MoneyField()
    amount_to = MoneyField()
    actual_rate = RateField()  # TJS за единицу иностранной валюты
    carrying_base = MoneyField()  # балансовая стоимость выбывшей суммы в TJS
    realized_difference = MoneyField(default=Decimal("0.00"))  # > 0 доход (4030), < 0 расход (6050)
    fee = MoneyField(default=Decimal("0.00"))
    fee_currency = models.CharField(max_length=3, blank=True)
    exchanged_at = models.DateField()
    responsible = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    comment = models.TextField(blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    fee_entry = models.ForeignKey("ledger.JournalEntry", null=True, on_delete=models.PROTECT, related_name="+")
    is_confidential = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "treasury_fx_exchange"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="fx_exchange_idem_unique"),
            models.CheckConstraint(condition=Q(amount_from__gt=0) & Q(amount_to__gt=0) & Q(fee__gte=0),
                                   name="fx_exchange_amounts_positive"),
        ]

    def __str__(self):
        return f"fx {self.amount_from}->{self.amount_to}"


class RevaluationTrigger(models.TextChoices):
    MANUAL = "MANUAL", "По команде директора"
    PERIOD_CLOSE = "PERIOD_CLOSE", "Закрытие месяца"


class FxRevaluation(CompanyScopedModel):
    """Переоценка валютных статей на дату (4031/6051). Запись неизменяема; виден только директору."""

    as_of = models.DateField()
    currency = models.CharField(max_length=3)
    rate = RateField()
    rate_source = models.CharField(max_length=16)
    rate_date = models.DateField()
    trigger = models.CharField(max_length=16, choices=RevaluationTrigger.choices)
    gain_total = MoneyField(default=Decimal("0.00"))
    loss_total = MoneyField(default=Decimal("0.00"))
    items = models.JSONField(default=list)  # [{account, money_account_id, …, amount, base_before, base_after, delta}]
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=200)
    is_confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "treasury_fx_revaluation"
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key", "currency"], name="fx_reval_idem_unique"),
            models.CheckConstraint(condition=Q(gain_total__gte=0) & Q(loss_total__gte=0) & Q(rate__gt=0),
                                   name="fx_reval_totals_non_negative"),
        ]
        indexes = [models.Index(fields=["company", "as_of"])]

    def __str__(self):
        return f"reval {self.currency} {self.as_of}"

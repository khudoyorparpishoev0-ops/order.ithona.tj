import datetime as dt
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .context import current_company_id
from .fields import MoneyField, RateField
from .ids import uuid7


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)

    class Meta:
        abstract = True


class Company(UUIDModel):
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=64, blank=True)
    base_currency = models.CharField(max_length=3, default="TJS")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_company"

    def __str__(self):
        return self.name


class CompanyScopedManager(models.Manager):
    """Закрыто по умолчанию: без контекста компании возвращает пустой набор."""

    def get_queryset(self):
        qs = super().get_queryset()
        company_id = current_company_id()
        if company_id is None:
            return qs.none()
        return qs.filter(company_id=company_id)


class CompanyScopedModel(UUIDModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")

    objects = CompanyScopedManager()
    # Без фильтра приложения (фикстуры, фоновые задачи). RLS в БД продолжает действовать.
    unscoped = models.Manager()

    class Meta:
        abstract = True
        base_manager_name = "unscoped"

    def save(self, *args, **kwargs):
        ctx_company = current_company_id()
        if self.company_id is None:
            if ctx_company is None:
                raise ValidationError("Не задана компания: нет контекста запроса")
            self.company_id = ctx_company
        elif ctx_company is not None and self.company_id != ctx_company:
            raise ValidationError("Объект принадлежит другой компании")
        super().save(*args, **kwargs)


class Currency(models.Model):
    code = models.CharField(max_length=3, primary_key=True)
    name = models.CharField(max_length=64)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "core_currency"

    def __str__(self):
        return self.code


class FxRateSource(models.TextChoices):
    NBT = "NBT", "Национальный банк Таджикистана"
    MANUAL = "MANUAL", "Ручной ввод"
    ACTUAL_DEAL = "ACTUAL_DEAL", "Фактический курс сделки"
    CARRYING = "CARRYING", "Балансовый курс"


class FxRate(CompanyScopedModel):
    """Курс валюты к базовой (TJS). Исторические курсы неизменяемы (триггер БД)."""

    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    rate = RateField()
    rate_date = models.DateField()
    source = models.CharField(max_length=16, choices=FxRateSource.choices)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_fx_rate"
        indexes = [models.Index(fields=["company", "currency", "rate_date"])]
        constraints = [models.CheckConstraint(condition=models.Q(rate__gt=0), name="fx_rate_positive")]

    def __str__(self):
        return f"{self.currency_id} {self.rate} {self.rate_date}"


class CompanySettings(CompanyScopedModel):
    """Настройки компании. Изменяет только CEO; изменения журналируются вызывающим сервисом."""

    company = models.OneToOneField(Company, on_delete=models.PROTECT, related_name="settings")
    # Решение директора №7: начальное значение 0 — бухгалтер ничего не закрывает самостоятельно.
    accountant_self_close_limit = MoneyField(default=Decimal("0.00"))
    cash_day_close_time = models.TimeField(default=dt.time(18, 0))
    transfer_confirm_hours = models.PositiveIntegerField(default=24)
    accountable_report_days = models.PositiveIntegerField(default=5)
    budget_warn_threshold_pct = models.PositiveIntegerField(default=80)
    # Лимиты обмена валют в TJS-эквиваленте. NULL — «не задано»: значение устанавливает только CEO.
    # Как трактовать «не задано» (без ограничения или обмен только CEO), решает модуль treasury по канону.
    fx_exchange_limit_per_operation = MoneyField(null=True, blank=True, default=None)
    fx_exchange_limit_per_day = MoneyField(null=True, blank=True, default=None)

    class Meta:
        db_table = "core_company_settings"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(accountant_self_close_limit__gte=0), name="self_close_limit_non_negative"
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(fx_exchange_limit_per_operation__isnull=True)
                     | models.Q(fx_exchange_limit_per_operation__gte=0))
                    & (models.Q(fx_exchange_limit_per_day__isnull=True) | models.Q(fx_exchange_limit_per_day__gte=0))
                ),
                name="fx_exchange_limits_non_negative",
            ),
        ]

    def __str__(self):
        return f"settings:{self.company_id}"


class Sequence(CompanyScopedModel):
    """Нумератор документов: (компания, ключ, год) → последнее выданное значение."""

    key = models.CharField(max_length=64)
    year = models.PositiveIntegerField(default=0)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = "core_sequence"
        constraints = [models.UniqueConstraint(fields=["company", "key", "year"], name="sequence_unique")]

    def __str__(self):
        return f"{self.key}/{self.year}={self.value}"


class IdempotencyRecord(CompanyScopedModel):
    """Сохранённый ответ командного POST: (компания, ключ) → отпечаток запроса и ответ."""

    key = models.CharField(max_length=128)
    fingerprint = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField()
    response_body = models.JSONField(null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_idempotency_record"
        constraints = [models.UniqueConstraint(fields=["company", "key"], name="idempotency_key_unique")]

    def __str__(self):
        return f"idem:{self.key}"

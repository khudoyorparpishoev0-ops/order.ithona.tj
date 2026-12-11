from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models import CompanyScopedModel, Currency


class _Counterparty(CompanyScopedModel):
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=128, blank=True)
    tax_id = models.CharField(max_length=32, blank=True)
    contact_person = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=64, blank=True)
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=512, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Идемпотентность создания: повтор с тем же ключом возвращает уже созданный объект.
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        abstract = True

    def __str__(self):
        return self.name


class Customer(_Counterparty):
    """Заказчик. Доступ — только CEO (поступления от заказчиков конфиденциальны)."""

    class Meta:
        db_table = "counterparties_customer"
        constraints = [
            models.UniqueConstraint("company", Lower("name"), name="customer_name_unique"),
            models.UniqueConstraint(
                fields=["company", "idempotency_key"], name="customer_idem_unique",
                condition=models.Q(idempotency_key__isnull=False),
            ),
        ]


class Supplier(_Counterparty):
    """Поставщик. Задолженность и история закупок считаются модулями payables/requests."""

    default_currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+", default="TJS")
    payment_terms_days = models.PositiveIntegerField(default=0)  # отсрочка оплаты, дней

    class Meta:
        db_table = "counterparties_supplier"
        constraints = [
            models.UniqueConstraint("company", Lower("name"), name="supplier_name_unique"),
            models.UniqueConstraint(
                fields=["company", "idempotency_key"], name="supplier_idem_unique",
                condition=models.Q(idempotency_key__isnull=False),
            ),
        ]

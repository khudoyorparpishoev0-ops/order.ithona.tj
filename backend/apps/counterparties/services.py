from django.db import IntegrityError, transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_user_id

from .models import Customer, Supplier

SUPPLIER_FIELDS = ("name", "short_name", "tax_id", "contact_person", "phone", "email", "address", "notes",
                   "default_currency_id", "payment_terms_days", "is_active")
CUSTOMER_FIELDS = ("name", "short_name", "tax_id", "contact_person", "phone", "email", "address", "notes", "is_active")


def _create(model, kind, data, idempotency_key):
    if idempotency_key:
        existing = model.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False
    try:
        with transaction.atomic():
            obj = model.objects.create(created_by_id=current_user_id(), idempotency_key=idempotency_key or None, **data)
    except IntegrityError as exc:
        raise DomainError("name_already_exists", "Контрагент с таким названием уже существует", status=409) from exc
    audit.record(f"{kind}.created", object_type=kind, object_id=obj.pk, data={"name": obj.name})
    return obj, True


def _update(obj, kind, data, allowed):
    before = {k: str(getattr(obj, k)) for k in data if k in allowed}
    for key, value in data.items():
        if key in allowed:
            setattr(obj, key, value)
    try:
        with transaction.atomic():
            obj.save()
    except IntegrityError as exc:
        raise DomainError("name_already_exists", "Контрагент с таким названием уже существует", status=409) from exc
    after = {k: str(getattr(obj, k)) for k in before}
    audit.record(f"{kind}.updated", object_type=kind, object_id=obj.pk, data={"before": before, "after": after})
    return obj


def create_supplier(data, idempotency_key=None):
    return _create(Supplier, "supplier", data, idempotency_key)


def update_supplier(supplier, data):
    return _update(supplier, "supplier", data, SUPPLIER_FIELDS)


def create_customer(data, idempotency_key=None):
    return _create(Customer, "customer", data, idempotency_key)


def update_customer(customer, data):
    return _update(customer, "customer", data, CUSTOMER_FIELDS)

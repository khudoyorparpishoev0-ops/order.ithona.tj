"""Чтение для других модулей. Запись — только через services."""
from .models import Customer, Supplier


def supplier_lookup():
    """Краткий список для выбора в заявке: только id и название, без реквизитов и сумм."""
    return Supplier.objects.filter(is_active=True).order_by("name").values("id", "name")


def get_supplier(supplier_id):
    return Supplier.objects.filter(pk=supplier_id).first()


def get_customer(customer_id):
    return Customer.objects.filter(pk=customer_id).first()

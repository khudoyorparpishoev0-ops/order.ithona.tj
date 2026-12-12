import uuid
from contextlib import contextmanager

import pytest
from django.db import DatabaseError, connection, transaction

from apps.audit.models import AuditEvent
from apps.core.context import company_context
from apps.core.rls import rls_context
from apps.counterparties.models import Customer, Supplier
from conftest import as_owner

pytestmark = pytest.mark.django_db
ROLES = ["CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]


@contextmanager
def no_default_context():
    """Строгий режим тестов подставляет телу теста контекст компании по умолчанию; проверка «без контекста
    не видно ничего» на время отключает эту подстановку (в остальных режимах ничего не делает)."""
    saved = getattr(connection, "_fin_default", None)
    connection._fin_default = None
    try:
        yield
    finally:
        connection._fin_default = saved


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


@pytest.fixture
def supplier(company):
    return Supplier.unscoped.create(company=company, name="ООО «Тест-Поставка»", phone="+992 000 00 00 00",
                                    tax_id="000000000", payment_terms_days=14)


@pytest.fixture
def customer(company):
    return Customer.unscoped.create(company=company, name="ООО «Тест-Заказчик»", tax_id="111111111")


# ---- права: поставщики ----

@pytest.mark.parametrize("role,expected", [("CEO", 200), ("ACCOUNTANT", 200), ("CASHIER", 404),
                                           ("CHIEF_ENGINEER", 404), ("REQUESTER", 404)])
def test_supplier_list_and_detail_by_role(api_client_for, supplier, role, expected):
    client = api_client_for(role)
    assert client.get("/api/v1/suppliers").status_code == expected
    assert client.get(f"/api/v1/suppliers/{supplier.pk}").status_code == expected


@pytest.mark.parametrize("role,expected", [("CEO", 201), ("ACCOUNTANT", 201), ("CASHIER", 404),
                                           ("CHIEF_ENGINEER", 404), ("REQUESTER", 404)])
def test_supplier_create_by_role(api_client_for, role, expected):
    resp = api_client_for(role).post("/api/v1/suppliers", {"name": "ИП Тестов"}, format="json", **idem())
    assert resp.status_code == expected
    assert Supplier.unscoped.count() == (1 if expected == 201 else 0)


@pytest.mark.parametrize("role,expected", [("CEO", 200), ("ACCOUNTANT", 404), ("CASHIER", 404),
                                           ("CHIEF_ENGINEER", 404), ("REQUESTER", 404)])
def test_supplier_update_only_ceo(api_client_for, supplier, role, expected):
    resp = api_client_for(role).patch(f"/api/v1/suppliers/{supplier.pk}", {"phone": "+992 111"}, format="json")
    assert resp.status_code == expected
    assert Supplier.unscoped.get(pk=supplier.pk).phone == ("+992 111" if expected == 200 else "+992 000 00 00 00")


@pytest.mark.parametrize("role", ROLES)
def test_supplier_lookup_all_roles_only_id_and_name(api_client_for, supplier, company, role):
    Supplier.unscoped.create(company=company, name="Неактивный", is_active=False)
    resp = api_client_for(role).get("/api/v1/suppliers/lookup")
    assert resp.status_code == 200
    rows = resp.json()["results"]
    assert rows == [{"id": str(supplier.pk), "name": supplier.name}]


# ---- права: заказчики только CEO ----

@pytest.mark.parametrize("role", ROLES)
def test_customers_only_ceo(api_client_for, customer, role):
    client = api_client_for(role)
    expected = 200 if role == "CEO" else 404
    assert client.get("/api/v1/customers").status_code == expected
    assert client.get(f"/api/v1/customers/{customer.pk}").status_code == expected
    assert client.patch(f"/api/v1/customers/{customer.pk}", {"phone": "1"}, format="json").status_code == expected
    created = client.post("/api/v1/customers", {"name": f"Новый {role}"}, format="json", **idem())
    assert created.status_code == (201 if role == "CEO" else 404)
    assert Customer.unscoped.count() == (2 if role == "CEO" else 1)


def test_anonymous_and_no_mfa_are_rejected(anon_client, api_client_for, supplier):
    for url in ("/api/v1/suppliers", "/api/v1/suppliers/lookup", "/api/v1/customers"):
        assert anon_client.get(url).status_code in (401, 403)
        assert api_client_for("CEO", mfa_ok=False).get(url).status_code in (401, 403)


# ---- поведение ----

def test_supplier_create_requires_idempotency_key_and_is_idempotent(api_client_for):
    client = api_client_for("ACCOUNTANT")
    assert client.post("/api/v1/suppliers", {"name": "ИП Тестов"}, format="json").status_code == 400
    key = idem()
    first = client.post("/api/v1/suppliers", {"name": "ИП Тестов", "default_currency": "USD"}, format="json", **key)
    second = client.post("/api/v1/suppliers", {"name": "ИП Тестов", "default_currency": "USD"}, format="json", **key)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["default_currency"] == "USD"
    assert Supplier.unscoped.count() == 1
    assert AuditEvent.objects.filter(action="supplier.created").count() == 1


def test_supplier_duplicate_name_case_insensitive(api_client_for, supplier):
    resp = api_client_for("CEO").post("/api/v1/suppliers", {"name": supplier.name.upper()}, format="json", **idem())
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "name_already_exists"


def test_supplier_unknown_currency_rejected(api_client_for):
    resp = api_client_for("CEO").post("/api/v1/suppliers", {"name": "X", "default_currency": "XXX"}, format="json",
                                      **idem())
    assert resp.status_code in (400, 422)


def test_update_is_audited(api_client_for, supplier):
    api_client_for("CEO").patch(f"/api/v1/suppliers/{supplier.pk}", {"phone": "+992 222"}, format="json")
    event = AuditEvent.objects.get(action="supplier.updated")
    assert str(event.object_id) == str(supplier.pk)


# ---- изоляция компаний ----

def test_other_company_is_invisible(api_client_for, other_company, other_ceo, supplier, customer):
    with as_owner():
        foreign_s = Supplier.unscoped.create(company=other_company, name="Чужой поставщик")
        foreign_c = Customer.unscoped.create(company=other_company, name="Чужой заказчик")
    ceo = api_client_for("CEO")
    assert [r["id"] for r in ceo.get("/api/v1/suppliers").json()["results"]] == [str(supplier.pk)]
    assert [r["id"] for r in ceo.get("/api/v1/suppliers/lookup").json()["results"]] == [str(supplier.pk)]
    assert [r["id"] for r in ceo.get("/api/v1/customers").json()["results"]] == [str(customer.pk)]
    assert ceo.get(f"/api/v1/suppliers/{foreign_s.pk}").status_code == 404
    assert ceo.patch(f"/api/v1/suppliers/{foreign_s.pk}", {"phone": "1"}, format="json").status_code == 404
    assert ceo.get(f"/api/v1/customers/{foreign_c.pk}").status_code == 404
    other = api_client_for(other_ceo)
    assert [r["id"] for r in other.get("/api/v1/suppliers").json()["results"]] == [str(foreign_s.pk)]
    # одинаковые названия в разных компаниях не конфликтуют
    assert other.post("/api/v1/suppliers", {"name": supplier.name}, format="json", **idem()).status_code == 201


def test_manager_without_context_returns_nothing(supplier):
    assert Supplier.objects.count() == 0
    with company_context(supplier.company_id):
        assert Supplier.objects.count() == 1


def test_rls_under_app_role(company, other_company, supplier, customer):
    with as_owner():
        Supplier.unscoped.create(company=other_company, name="Чужой поставщик")
        Customer.unscoped.create(company=other_company, name="Чужой заказчик")
    with rls_context(company.pk, role="ACCOUNTANT"):
        assert list(Supplier.unscoped.values_list("pk", flat=True)) == [supplier.pk]
        assert list(Customer.unscoped.values_list("pk", flat=True)) == [customer.pk]
        with pytest.raises(DatabaseError), transaction.atomic():
            Supplier.unscoped.bulk_create([Supplier(company=other_company, name="Подлог")])
    with no_default_context(), rls_context(None):
        assert Supplier.unscoped.count() == 0 and Customer.unscoped.count() == 0

import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.audit.models import AuditEvent
from apps.core.context import company_context
from apps.core.rls import rls_context
from apps.counterparties.tests.test_counterparties import no_default_context
from apps.expenses import defaults, selectors, services
from apps.expenses.models import BudgetItem, ExpenseCategory, RequiredDocumentRule
from conftest import as_owner

pytestmark = pytest.mark.django_db
ROLES = ["CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]
ADMIN_CODES = {"OFFICE_SALARY", "RENT", "INTERNET", "TELECOM", "UTILITIES", "TAXES", "STATIONERY", "BANK_FEES",
               "TRANSPORT", "SOFTWARE", "OFFICE_MAINTENANCE", "OTHER"}


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


@pytest.fixture
def seeded(company):
    services.seed_defaults(company.pk)
    return company


def cat(company, code):
    return ExpenseCategory.unscoped.get(company=company, code=code)


# ---- сид ----

def test_seed_creates_admin_categories_and_is_idempotent(company):
    # справочники создаются вместе с компанией (core.company_bootstrap); повторный сид ничего не дублирует
    assert ExpenseCategory.unscoped.filter(company=company).count() == len(defaults.CATEGORIES)
    assert services.seed_defaults(company.pk) == 0
    assert ExpenseCategory.unscoped.filter(company=company).count() == len(defaults.CATEGORIES)
    admin = set(ExpenseCategory.unscoped.filter(company=company, kind="ADMINISTRATIVE")
                .values_list("code", flat=True))
    assert admin == ADMIN_CODES  # 12 категорий ТЗ §21
    capital = ExpenseCategory.unscoped.filter(company=company, is_capital_asset=True)
    assert capital.count() == 1 and capital.get().kind == "CAPITAL_ASSET"
    project_items = set(ExpenseCategory.unscoped.filter(company=company, kind="PROJECT")
                        .values_list("budget_item", flat=True))
    assert project_items == set(BudgetItem.values) and "LABOR" in project_items
    rules = RequiredDocumentRule.unscoped.filter(company=company)
    assert rules.count() > 0
    assert not ExpenseCategory.unscoped.filter(company=company, document_rules__isnull=True).exists()


def test_seed_is_per_company(company, other_company):
    with as_owner():  # сравнение наборов двух компаний — служебная проверка вне контекста одной компании
        for one in (company, other_company):  # у каждой компании свой набор, созданный при её создании
            assert ExpenseCategory.unscoped.filter(company=one).count() == len(defaults.CATEGORIES)
            assert services.seed_defaults(one.pk) == 0
        own = set(ExpenseCategory.unscoped.filter(company=company).values_list("pk", flat=True))
        assert not own & set(ExpenseCategory.unscoped.filter(company=other_company).values_list("pk", flat=True))


# ---- селектор обязательных документов ----

def test_required_documents_thresholds(seeded):
    with company_context(seeded.pk):
        rule = RequiredDocumentRule.objects.filter(requirement="CONDITIONAL").select_related("category").first()
        assert rule is not None and rule.min_amount == Decimal(str(defaults.CONTRACT_THRESHOLD))
        below = selectors.required_documents(rule.category_id, rule.min_amount - Decimal("0.01"))
        at = selectors.required_documents(rule.category_id, rule.min_amount)
        assert rule.doc_type not in below["required"]
        assert rule.doc_type in at["required"]  # граница включительно


def test_acknowledgement_limit(seeded):
    with company_context(seeded.pk):
        rule = RequiredDocumentRule.objects.filter(doc_type="ACKNOWLEDGEMENT").first()
        if rule is None:
            pytest.skip("в матрице по умолчанию нет расписок")
        assert selectors.required_documents(rule.category_id, rule.max_amount)["acknowledgement_allowed"] is True
        over = selectors.required_documents(rule.category_id, rule.max_amount + Decimal("0.01"))
        assert over["acknowledgement_allowed"] is False
        assert "ACKNOWLEDGEMENT" not in over["alternatives"] + over["required"]


# ---- права ----

@pytest.mark.parametrize("role", ROLES)
def test_categories_readable_by_all_roles(api_client_for, seeded, role):
    ExpenseCategory.unscoped.filter(company=seeded, code="RENT").update(is_active=False)
    resp = api_client_for(role).get("/api/v1/expense-categories")
    assert resp.status_code == 200
    codes = {r["code"] for r in resp.json()["results"]}
    assert ("RENT" in codes) is (role == "CEO")  # неактивные видит только CEO
    assert "INTERNET" in codes
    c = cat(seeded, "INTERNET")
    docs = api_client_for(role).get(f"/api/v1/expense-categories/{c.pk}/required-documents")
    assert docs.status_code == 200 and len(docs.json()["rules"]) > 0


@pytest.mark.parametrize("role", ROLES)
def test_category_mutations_only_ceo(api_client_for, seeded, role):
    client = api_client_for(role)
    c = cat(seeded, "INTERNET")
    ok = role == "CEO"
    created = client.post("/api/v1/expense-categories",
                          {"code": "TEST_CAT", "name": "Тест", "kind": "ADMINISTRATIVE"}, format="json", **idem())
    assert created.status_code == (201 if ok else 404)
    patched = client.patch(f"/api/v1/expense-categories/{c.pk}", {"name": "Интернет 2"}, format="json")
    assert patched.status_code == (200 if ok else 404)
    put = client.put(f"/api/v1/expense-categories/{c.pk}/required-documents",
                     {"rules": [{"doc_type": "INVOICE", "requirement": "REQUIRED", "payment_form": "ANY"}]},
                     format="json")
    assert put.status_code == (200 if ok else 404)
    fresh = cat(seeded, "INTERNET")
    assert (fresh.name == "Интернет 2") is ok
    doc_types = list(RequiredDocumentRule.unscoped.filter(category=fresh).values_list("doc_type", flat=True))
    assert (doc_types == ["INVOICE"]) is ok
    assert ExpenseCategory.unscoped.filter(company=seeded, code="TEST_CAT").exists() is ok


def test_matrix_change_is_audited_and_validated(api_client_for, seeded):
    client = api_client_for("CEO")
    c = cat(seeded, "RENT")
    dup = {"rules": [{"doc_type": "INVOICE", "requirement": "REQUIRED", "payment_form": "ANY"}] * 2}
    assert client.put(f"/api/v1/expense-categories/{c.pk}/required-documents", dup, format="json").status_code == 422
    good = {"rules": [{"doc_type": "CONTRACT", "requirement": "CONDITIONAL", "payment_form": "ANY",
                       "min_amount": "5000.00"}]}
    assert client.put(f"/api/v1/expense-categories/{c.pk}/required-documents", good, format="json").status_code == 200
    assert AuditEvent.objects.filter(action="required_documents.replaced").count() == 1
    with company_context(seeded.pk):
        assert selectors.required_documents(c.pk, Decimal("5000.00"))["required"] == ["CONTRACT"]
        assert selectors.required_documents(c.pk, Decimal("4999.99"))["required"] == []


def test_duplicate_code_and_missing_key(api_client_for, seeded):
    client = api_client_for("CEO")
    body = {"code": "RENT", "name": "Дубль", "kind": "ADMINISTRATIVE"}
    assert client.post("/api/v1/expense-categories", body, format="json").status_code == 400
    assert client.post("/api/v1/expense-categories", body, format="json", **idem()).status_code == 409


def test_service_refuses_non_ceo(seeded):
    from apps.core.api_errors import DomainError
    with company_context(seeded.pk, role="ACCOUNTANT"):
        c = ExpenseCategory.objects.get(code="RENT")
        with pytest.raises(DomainError):
            services.replace_rules(c, [])
        with pytest.raises(DomainError):
            services.update_category(c, {"name": "x"})


def test_anonymous_rejected(anon_client, api_client_for):
    assert anon_client.get("/api/v1/expense-categories").status_code in (401, 403)
    assert api_client_for("CEO", mfa_ok=False).get("/api/v1/expense-categories").status_code in (401, 403)


# ---- изоляция ----

def test_other_company_isolation(api_client_for, seeded, other_company, other_ceo):
    with as_owner():
        services.seed_defaults(other_company.pk)
        foreign = cat(other_company, "RENT")
    ceo = api_client_for("CEO")
    ids = {r["id"] for r in ceo.get("/api/v1/expense-categories").json()["results"]}
    assert str(foreign.pk) not in ids and len(ids) == len(defaults.CATEGORIES)
    assert ceo.get(f"/api/v1/expense-categories/{foreign.pk}/required-documents").status_code == 404
    assert ceo.patch(f"/api/v1/expense-categories/{foreign.pk}", {"name": "взлом"}, format="json").status_code == 404
    with as_owner():
        assert cat(other_company, "RENT").name == foreign.name


def test_rls_under_app_role(seeded, other_company):
    with as_owner():
        services.seed_defaults(other_company.pk)
    with rls_context(seeded.pk, role="REQUESTER"):
        assert set(ExpenseCategory.unscoped.values_list("company_id", flat=True)) == {seeded.pk}
        assert set(RequiredDocumentRule.unscoped.values_list("company_id", flat=True)) == {seeded.pk}
        with pytest.raises(DatabaseError), transaction.atomic():
            ExpenseCategory.unscoped.bulk_create(
                [ExpenseCategory(company=other_company, code="HACK", name="x", kind="ADMINISTRATIVE")])
    with no_default_context(), rls_context(None):
        assert ExpenseCategory.unscoped.count() == 0

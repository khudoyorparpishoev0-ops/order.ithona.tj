"""Фикстуры заявок. Все суммы, названия и лица вымышленные."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.core.context import company_context
from apps.counterparties.models import Supplier
from apps.expenses.models import ExpenseCategory
from apps.expenses.services import seed_defaults
from apps.projects.models import Budget, BudgetLine, Project
from apps.requests import services
from apps.treasury.tests.conftest import bal, fund, make_accounts

D = Decimal
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
__all__ = ["D", "TODAY", "as_user", "bal", "fund", "key", "make_request", "approved_request", "pay", "add_doc",
           "verify", "upload_file", "PDF"]


def key():
    return f"k-{uuid.uuid4()}"


def as_user(user):
    return company_context(user.company_id, user.pk, user.role)


@pytest.fixture
def env(company, users):
    """Компания со счетами, справочниками, поставщиком и проектом с утверждённым бюджетом."""
    seed_defaults(company.pk)
    acc = make_accounts(company, users)
    project = Project.unscoped.create(company=company, code="PRJ-T1", name="Объект «Тест»", status="ACTIVE")
    budget = Budget.unscoped.create(company=company, project=project, version=1, status="APPROVED",
                                    warn_threshold_pct=80)
    for item, amount in {"MATERIALS": "50000.00", "EQUIPMENT": "20000.00", "LABOR": "10000.00"}.items():
        BudgetLine.unscoped.create(company=company, budget=budget, budget_item=item, amount=D(amount))
    cat = {c.code: c for c in ExpenseCategory.unscoped.filter(company=company)}
    supplier = Supplier.unscoped.create(company=company, name="ООО «Тест-Поставка»")
    fund(users["CEO"], acc.office, "100000.00")
    fund(users["CEO"], acc.bank, "50000.00")
    return SimpleNamespace(company=company, users=users, acc=acc, project=project, cat=cat, supplier=supplier,
                           ceo=users["CEO"], cashier=users["CASHIER"], accountant=users["ACCOUNTANT"],
                           requester=users["REQUESTER"], engineer=users["CHIEF_ENGINEER"])


def make_request(env, user, amount="30000.00", category="MATERIALS", project=True, **extra):
    data = {"purpose": "Закупка для объекта", "expense_category_id": env.cat[category].pk,
            "requested_amount": D(amount), "supplier_id": env.supplier.pk, **extra}
    if project:
        data["project_id"] = env.project.pk
    with as_user(user):
        req, _ = services.create_request(data, key())
    return req


def approved_request(env, user=None, amount="30000.00", **extra):
    user = user or env.accountant
    approve_kwargs = extra.pop("approve", {})
    req = make_request(env, user, amount, **extra)
    with as_user(user):
        services.submit(req.pk)
    with as_user(env.ceo):
        req, _ = services.approve(req.pk, **approve_kwargs)
    return req


def pay(env, user, req, amount, account=None, **kw):
    account = account or env.acc.office
    with as_user(user):
        payment, req, warnings = services.pay(req.pk, money_account_id=account.pk, amount=D(amount),
                                              idempotency_key=kw.pop("idempotency_key", None) or key(), **kw)
    return payment, req, warnings


PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def _documents_storage(settings, tmp_path):
    settings.DOCUMENTS_STORAGE = "local"
    settings.DOCUMENTS_ROOT = str(tmp_path / "documents")
    settings.DOCUMENTS_SCANNER = "null"
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = False
    services.ensure_document_access()


def upload_file(user, content=None, name="doc.pdf"):
    """Загрузка файла в хранилище от имени пользователя; содержимое по умолчанию уникально."""
    from apps.documents import services as document_services

    content = content or PDF + uuid.uuid4().bytes
    with as_user(user):
        return document_services.upload(user, name=name, content=content).file


def add_doc(env, user, req, amount, doc_type="WAYBILL", number=None, **kw):
    if "source_document_id" not in kw and "file_ids" not in kw:
        kw["file_ids"] = [upload_file(user, kw.pop("content", None)).pk]
    data = {"doc_type": doc_type, "number": number or f"Н-{uuid.uuid4().hex[:8]}", "document_date": TODAY,
            "amount": D(amount), "received_on": TODAY, **kw}
    with as_user(user):
        alloc, _ = services.register_document(req.pk, data, key())
    return alloc


def verify(env, user, req, alloc, result="VERIFIED", **kw):
    with as_user(user):
        return services.verify_document(req.pk, alloc.pk, result=result, **kw)

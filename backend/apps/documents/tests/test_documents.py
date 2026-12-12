import datetime as dt
import threading
import uuid
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.utils import IntegrityError

from apps.core import rls
from apps.core.api_errors import DomainError
from apps.counterparties.models import Supplier
from apps.documents import access, services
from apps.documents.models import Document, DocumentAllocation, StoredFile

from .conftest import PDF

D = Decimal


@pytest.fixture
def ctx(company, users):
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        yield users["ACCOUNTANT"]


def _doc(user, **kw):
    params = {"doc_type": "WAYBILL", "doc_date": dt.date(2027, 1, 10), "total_amount": D("1000.00"),
              "currency": "TJS", "number": "Н-15"}
    params.update(kw)
    return services.register_document(user, **params)


def test_register_document_defaults(ctx):
    doc = _doc(ctx)
    assert (doc.verification_status, doc.confirms_receipt, doc.uploaded_by_id) == ("REGISTERED", True, ctx.pk)
    assert _doc(ctx, doc_type="CONTRACT", number="Д-1").confirms_receipt is False
    assert _doc(ctx, doc_type="PAYMENT_ORDER", number="П-1").confirms_receipt is False
    assert _doc(ctx, doc_type="INVOICE", number="С-1", confirms_receipt=False).confirms_receipt is False


def test_document_amount_must_be_positive_decimal(ctx):
    with pytest.raises(Exception):  # noqa: B017, PT011 — ValidationError модели
        _doc(ctx, total_amount=D("0.00"))
    doc = _doc(ctx, total_amount=D("0.10") + D("0.20"))
    doc.refresh_from_db()
    assert doc.total_amount == D("0.30")


def test_allocations_cannot_exceed_document_total(ctx):
    doc = _doc(ctx)
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    services.allocate(doc, target_type="payment_request", target_id=a, amount=D("600.00"), user=ctx)
    services.allocate(doc, target_type="payment_request", target_id=b, amount=D("400.00"), user=ctx)
    assert services.unallocated(doc) == D("0.00")
    with pytest.raises(DomainError) as err:
        services.allocate(doc, target_type="payment_request", target_id=c, amount=D("0.01"), user=ctx)
    assert err.value.code == "allocation_exceeds_document" and err.value.status_code == 409
    with pytest.raises(DomainError) as err:
        services.allocate(doc, target_type="payment_request", target_id=a, amount=D("0.00"), user=ctx)
    assert err.value.code == "validation_error"
    assert services.allocated_total(doc) == D("1000.00")


def test_same_target_cannot_be_allocated_twice(ctx):
    doc, target = _doc(ctx), uuid.uuid4()
    services.allocate(doc, target_type="payment_request", target_id=target, amount=D("100.00"))
    with pytest.raises(DomainError) as err:
        services.allocate(doc, target_type="payment_request", target_id=target, amount=D("100.00"))
    assert err.value.code == "allocation_exists"


def test_database_trigger_enforces_allocation_limit_without_service(ctx):
    doc = _doc(ctx)
    DocumentAllocation.objects.create(document=doc, target_id=uuid.uuid4(), amount=D("999.99"))
    for attempt in (lambda: DocumentAllocation.objects.create(document=doc, target_id=uuid.uuid4(), amount=D("0.02")),
                    lambda: DocumentAllocation.objects.filter(document=doc).update(amount=D("1000.01")),
                    lambda: Document.objects.filter(pk=doc.pk).update(total_amount=D("999.98"))):
        with pytest.raises(IntegrityError, match="allocation_exceeds_document"), transaction.atomic():
            attempt()
    DocumentAllocation.objects.create(document=doc, target_id=uuid.uuid4(), amount=D("0.01"))


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_concurrent_allocations_do_not_overspend_document(company, users):
    user = users["ACCOUNTANT"]
    with rls.rls_context(company.pk, user.pk, "ACCOUNTANT"):
        doc = _doc(user)
    results, barrier = [], threading.Barrier(4)

    def worker():
        try:
            barrier.wait(timeout=10)
            with rls.rls_context(company.pk, user.pk, "ACCOUNTANT"):
                services.allocate(doc, target_type="payment_request", target_id=uuid.uuid4(), amount=D("400.00"))
            results.append("ok")
        except DomainError as exc:
            results.append(exc.code)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    assert sorted(results) == ["allocation_exceeds_document"] * 2 + ["ok"] * 2
    with rls.rls_context(company.pk, user.pk, "ACCOUNTANT"):
        assert services.allocated_total(doc) == D("800.00")


def test_verification_requires_receipt_date_and_locks_document(ctx, users):
    stored = services.upload(ctx, name="n.pdf", content=PDF).file
    doc = _doc(ctx, files=(stored,))
    assert doc.content_hash == stored.sha256
    with pytest.raises(DomainError) as err:
        services.mark_verified(doc, verified_by=users["CEO"])
    assert err.value.code == "received_on_required"
    doc = services.mark_verified(doc, verified_by=users["CEO"], received_on=dt.date(2027, 1, 12))
    assert (doc.verification_status, doc.received_on, doc.verified_by_id) == (
        "VERIFIED", dt.date(2027, 1, 12), users["CEO"].pk)
    assert StoredFile.objects.get(pk=stored.pk).is_locked is True
    with pytest.raises(DomainError) as err:
        services.mark_verified(doc, verified_by=users["CEO"])
    assert err.value.code == "document_not_registered"
    with pytest.raises(DomainError) as err:
        services.delete_file(ctx, StoredFile.objects.get(pk=stored.pk))
    assert err.value.code == "document_locked"



def test_file_of_registered_unverified_document_is_not_deletable(ctx, users):
    """D-24: скан зарегистрированного, но не проверенного документа удалить нельзя."""
    stored = services.upload(ctx, name="n.pdf", content=PDF).file
    _doc(ctx, files=(stored,))
    with pytest.raises(DomainError) as err:
        services.delete_file(ctx, StoredFile.objects.get(pk=stored.pk))
    assert err.value.code == "document_locked"
    assert StoredFile.objects.filter(pk=stored.pk).exists()


@pytest.mark.parametrize("sql", [
    "UPDATE documents_document SET total_amount = 1 WHERE id = %s",
    "UPDATE documents_document SET verification_status = 'REGISTERED' WHERE id = %s",
    "UPDATE documents_document SET received_on = '2026-12-31' WHERE id = %s",
    "UPDATE documents_document SET number = 'x' WHERE id = %s",
    "DELETE FROM documents_document WHERE id = %s",
])
def test_verified_document_is_immutable_in_database(ctx, users, sql):
    doc = services.mark_verified(_doc(ctx), verified_by=users["CEO"], received_on=dt.date(2027, 1, 12))
    with pytest.raises(Exception, match="immutable_row"), transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(sql, [doc.pk])


def test_contract_can_be_verified_without_receipt_date(ctx, users):
    doc = services.mark_verified(_doc(ctx, doc_type="CONTRACT"), verified_by=users["CEO"])
    assert doc.received_on is None and doc.confirms_receipt is False


def test_reject_requires_reason_and_blocks_allocation(ctx, users):
    doc = _doc(ctx)
    with pytest.raises(DomainError) as err:
        services.mark_rejected(doc, rejected_by=users["CEO"], reason=" ")
    assert err.value.code == "reason_required"
    doc = services.mark_rejected(doc, rejected_by=users["CEO"], reason="нечитаемая копия")
    with pytest.raises(DomainError) as err:
        services.allocate(doc, target_type="payment_request", target_id=uuid.uuid4(), amount=D("1.00"))
    assert err.value.code == "document_rejected"


def test_confidential_document_only_ceo(company, users):
    accountant, ceo = users["ACCOUNTANT"], users["CEO"]
    with rls.rls_context(company.pk, accountant.pk, "ACCOUNTANT"), pytest.raises(DomainError):
        _doc(accountant, is_confidential=True)
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        doc = _doc(ceo, is_confidential=True)
    with rls.rls_context(company.pk, accountant.pk, "ACCOUNTANT"):
        assert Document.unscoped.filter(pk=doc.pk).count() == 0
        # распределение на невидимый документ невозможно даже прямой вставкой
        with pytest.raises(Exception, match="allocation_document_unavailable|row-level"), transaction.atomic():
            DocumentAllocation.objects.create(document_id=doc.pk, target_id=uuid.uuid4(), amount=D("1.00"))


def test_documents_isolated_between_companies(company, other_company, users, other_ceo):
    with rls.rls_context(company.pk, users["CEO"].pk, "CEO"):
        doc = _doc(users["CEO"])
    with rls.rls_context(other_company.pk, other_ceo.pk, "CEO"):
        assert Document.unscoped.count() == 0
        assert services.similar_documents(other_ceo, _doc(other_ceo)) == []
    assert Document.unscoped.filter(pk=doc.pk).exists()


def test_similar_documents_respect_access(company, users):
    accountant, cashier, ceo = users["ACCOUNTANT"], users["CASHIER"], users["CEO"]
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        supplier = Supplier.objects.create(name="ООО «Вымышленный поставщик»")
    with rls.rls_context(company.pk, accountant.pk, "ACCOUNTANT"):
        first = _doc(accountant, supplier=supplier)
        second = _doc(accountant, supplier=supplier)
        assert services.similar_documents(accountant, second) == [first]
    with rls.rls_context(company.pk, cashier.pk, "CASHIER"):
        third = _doc(cashier, supplier=supplier)
        assert services.similar_documents(cashier, third) == []  # чужие документы не раскрываются
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        assert len(services.similar_documents(ceo, third)) == 2


def test_document_visible_through_allocation_target(company, users):
    accountant, requester = users["ACCOUNTANT"], users["REQUESTER"]
    target = uuid.uuid4()
    access.register("payment_request", can_view=lambda user, oid: oid == target and user.pk == requester.pk)
    with rls.rls_context(company.pk, accountant.pk, "ACCOUNTANT"):
        stored = services.upload(accountant, name="n.pdf", content=PDF).file
        doc = _doc(accountant, files=(stored,))
        assert access.can_view_file(requester, StoredFile.objects.get(pk=stored.pk)) is False
        services.allocate(doc, target_type="payment_request", target_id=target, amount=D("10.00"))
        assert access.can_view_file(requester, StoredFile.objects.get(pk=stored.pk)) is True
        assert access.can_view_file(users["CASHIER"], StoredFile.objects.get(pk=stored.pk)) is False

import datetime as dt
import hashlib
import uuid
from decimal import Decimal

import pytest
from rest_framework.exceptions import NotFound

from apps.core import rls
from apps.documents import access, selectors, services

from .conftest import PDF

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company, users):
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        yield users["ACCOUNTANT"]


def _doc(user, **kw):
    params = {"doc_type": "WAYBILL", "doc_date": dt.date(2027, 1, 10), "total_amount": Decimal("1000.00"),
              "currency": "TJS", "number": "Н-77"}
    params.update(kw)
    return services.register_document(user, **params)


def test_document_info_carries_server_side_facts(ctx, users):
    stored = services.upload(ctx, name="n.pdf", content=PDF).file
    doc = _doc(ctx, files=(stored,))
    info = selectors.document_info(ctx, doc.pk)
    assert info.verification_status == "REGISTERED" and info.received_on is None and info.verified_by_id is None
    assert info.content_hash == hashlib.sha256(PDF).hexdigest() == info.files[0].sha256
    assert info.files[0].av_status == stored.av_status and info.total_amount == Decimal("1000.00")
    services.mark_verified(doc, verified_by=users["CEO"], received_on=dt.date(2027, 1, 12))
    info = selectors.document_info(ctx, doc.pk)
    assert (info.verification_status, info.received_on, info.verified_by_id) == (
        "VERIFIED", dt.date(2027, 1, 12), users["CEO"].pk)
    assert info.files[0].is_locked is True
    assert selectors.file_info(ctx, stored.pk).sha256 == info.content_hash


def test_closed_and_missing_objects_are_indistinguishable(ctx, users):
    stored = services.upload(ctx, name="n.pdf", content=PDF).file
    doc = _doc(ctx, files=(stored,))
    stranger = users["REQUESTER"]
    for target in (doc.pk, uuid.uuid4(), "not-a-uuid"):
        with pytest.raises(NotFound):
            selectors.document_info(stranger, target)
    for target in (stored.pk, uuid.uuid4(), "not-a-uuid"):
        with pytest.raises(NotFound):
            selectors.file_info(stranger, target)
    assert selectors.system_document_info(uuid.uuid4()) is None
    assert selectors.system_document_info(doc.pk).id == doc.pk


def test_whoever_sees_the_owner_sees_the_document(ctx, users):
    doc = _doc(ctx, files=(services.upload(ctx, name="n.pdf", content=PDF).file,))
    request_id = uuid.uuid4()
    services.allocate(doc, target_type="probe_request", target_id=request_id, amount=Decimal("400.00"), user=ctx)
    cashier = users["CASHIER"]
    with pytest.raises(NotFound):
        selectors.document_info(cashier, doc.pk)
    access.register("probe_request", can_view=lambda user, owner_id: user.role == "CASHIER" and owner_id == request_id)
    try:
        info = selectors.document_info(cashier, doc.pk)
        assert selectors.file_info(cashier, info.files[0].id).document_id == doc.pk
        with pytest.raises(NotFound):
            selectors.document_info(users["REQUESTER"], doc.pk)
    finally:
        access.unregister("probe_request")


def test_documents_with_hash_finds_duplicates_without_exposing_them(ctx):
    first = _doc(ctx, files=(services.upload(ctx, name="a.pdf", content=PDF).file,))
    second = _doc(ctx, number="Н-78", files=(services.upload(ctx, name="b.pdf", content=PDF).file,))
    digest = hashlib.sha256(PDF).hexdigest()
    assert selectors.documents_with_hash(digest) == sorted([first.pk, second.pk])
    assert selectors.documents_with_hash(digest, exclude_document_id=second.pk) == [first.pk]
    assert selectors.documents_with_hash("") == [] and selectors.documents_with_hash("0" * 64) == []

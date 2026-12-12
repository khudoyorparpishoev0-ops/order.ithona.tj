"""Документы заявки живут в хранилище documents: клиент не задаёт ни контрольную сумму, ни статус (T-12, T-16)."""
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.core.context import company_context
from apps.documents import services as document_services
from apps.documents.models import Document, DocumentAllocation, StoredFile
from apps.ledger import selectors as ledger_selectors
from apps.requests import services
from conftest import as_owner

from .conftest import PDF, TODAY, D, add_doc, approved_request, as_user, key, pay, upload_file, verify


def code(e):
    return e.value.code


def _data(file_ids, **kw):
    return {"doc_type": "WAYBILL", "number": f"Н-{uuid.uuid4().hex[:6]}", "document_date": TODAY,
            "amount": D("100.00"), "received_on": TODAY, "file_ids": file_ids, **kw}


def test_document_is_backed_by_storage_and_hash_is_server_side(env):
    req = approved_request(env)
    content = PDF + b"server-hash"
    alloc = add_doc(env, env.accountant, req, "7000.00", content=content, file_sha256="00" * 32,
                    document_id=uuid.uuid4())  # клиентские «хеш» и «id» игнорируются
    stored = Document.unscoped.get(pk=alloc.document.document_id)
    file = StoredFile.unscoped.get(document=stored)
    import hashlib

    assert alloc.document.file_sha256 == file.sha256 == hashlib.sha256(content).hexdigest()
    assert stored.verification_status == "REGISTERED" and stored.uploaded_by_id == env.accountant.pk
    row = DocumentAllocation.unscoped.get(document=stored)
    assert (row.target_type, row.target_id, row.amount) == ("payment_request", req.pk, D("7000.00"))


def test_document_requires_file_and_rejects_foreign_or_missing_files(env, other_company):
    req = approved_request(env)
    with as_user(env.accountant):
        with pytest.raises(DomainError) as e:
            services.register_document(req.pk, _data([]), key())
        assert code(e) == "file_required"
        with pytest.raises(DomainError) as e:  # несуществующий файл
            services.register_document(req.pk, _data([uuid.uuid4()]), key())
        assert e.value.status_code == 404
    foreign_file = upload_file(env.requester)  # файл другого сотрудника, ещё не прикреплён
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.register_document(req.pk, _data([foreign_file.pk]), key())
    assert e.value.status_code == 404
    # файл другой компании: тот же ответ, что и на несуществующий
    from apps.identity.models import User

    with as_owner():
        stranger = User.objects.create(company=other_company, email="x-doc@example.test", full_name="Чужой",
                                       role="ACCOUNTANT")
    with company_context(other_company.pk, stranger.pk, "ACCOUNTANT"):
        other_file = document_services.upload(stranger, name="a.pdf", content=PDF + b"other").file
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.register_document(req.pk, _data([other_file.pk]), key())
    assert e.value.status_code == 404
    assert not Document.unscoped.filter(company=env.company).exists()


def test_file_cannot_back_two_documents(env):
    req = approved_request(env)
    file = upload_file(env.accountant)
    with as_user(env.accountant):
        services.register_document(req.pk, _data([file.pk]), key())
        with pytest.raises(DomainError) as e:
            services.register_document(req.pk, _data([file.pk]), key())
    assert e.value.status_code in (404, 409)


def test_t12_same_scan_by_another_user_is_duplicate_without_details(env):
    a = approved_request(env)
    b = approved_request(env, user=env.requester, amount="5000.00")
    scan = PDF + b"invoice-77"
    add_doc(env, env.accountant, a, "1000.00", content=scan)
    with pytest.raises(DomainError) as e:  # заявитель не видит заявку бухгалтера, но дубликат блокируется
        add_doc(env, env.requester, b, "1000.00", content=scan)
    assert code(e) == "duplicate_document" and not e.value.details


def test_allocation_across_requests_is_limited_by_storage(env):
    a, b = approved_request(env), approved_request(env, amount="5000.00")
    first = add_doc(env, env.accountant, a, "7000.00", document_amount=D("10000.00"))
    stored = Document.unscoped.get(pk=first.document.document_id)
    with as_user(env.accountant):
        with pytest.raises(DomainError) as e:
            services.register_document(b.pk, {"source_document_id": first.document_id, "amount": D("3000.01")}, key())
        assert code(e) == "allocation_exceeds_document"
        services.register_document(b.pk, {"source_document_id": first.document_id, "amount": D("3000.00"),
                                          "received_on": TODAY}, key())
    with as_user(env.ceo):
        assert document_services.unallocated(stored) == D("0.00")


def test_verification_locks_storage_document_and_rejection_frees_amount(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "7000.00")
    good = add_doc(env, env.accountant, req, "7000.00")
    bad = add_doc(env, env.accountant, req, "500.00", doc_type="CASH_RECEIPT", confirms_receipt=False)
    verify(env, env.ceo, req, good)
    stored = Document.unscoped.get(pk=good.document.document_id)
    assert stored.verification_status == "VERIFIED" and stored.verified_by_id == env.ceo.pk
    assert stored.received_on == TODAY
    assert StoredFile.unscoped.get(document=stored).is_locked
    verify(env, env.ceo, req, bad, result="REJECTED", comment="не тот чек")
    rejected = Document.unscoped.get(pk=bad.document.document_id)
    assert rejected.verification_status == "REJECTED" and not rejected.allocations.exists()
    with as_user(env.ceo):
        assert ledger_selectors.account_balance(env.company.pk, "5010").amount_base == D("7000.00")


def test_file_access_follows_request_visibility(env):
    req = approved_request(env)  # заявка бухгалтера
    alloc = add_doc(env, env.accountant, req, "100.00")
    file = StoredFile.unscoped.get(document_id=alloc.document.document_id)
    for user in (env.accountant, env.ceo, env.cashier):  # кассир видит утверждённые открытые заявки
        with as_user(user):
            assert document_services.get_file(user, file.pk).pk == file.pk
    for user in (env.requester, env.engineer):
        with as_user(user), pytest.raises(DomainError) as e:
            document_services.get_file(user, file.pk)
        assert e.value.status_code == 404


def test_period_close_checklist_and_reversal_guard(env):
    from apps.adjustments import services as adjustments
    from apps.ledger import services as ledger
    from apps.requests.models import Payment

    req = approved_request(env)
    payment, req, _ = pay(env, env.cashier, req, "7000.00")
    doc = add_doc(env, env.accountant, req, "7000.00")
    start = TODAY.replace(day=1)
    with as_user(env.ceo):
        codes = {i.code: i for i in ledger.close_check(company_id=env.company.pk, period_type="MONTH",
                                                       start_date=start)}
    assert {"requests_not_closed", "documents_pending_verification", "paid_without_verified_documents"} <= set(codes)
    assert not codes["requests_not_closed"].blocking
    verify(env, env.ceo, req, doc, result="DISCREPANCY", comment="сумма не сходится")
    with as_user(env.ceo):
        codes = {i.code: i for i in ledger.close_check(company_id=env.company.pk, period_type="MONTH",
                                                       start_date=start)}
        assert codes["request_document_discrepancies"].blocking
        # сторно оплаты заявки доступно только через корректировку с обработчиком заявок; запрос принимается
        entry_id = Payment.unscoped.get(pk=payment.pk).entry_id
        adj = adjustments.request_adjustment(company_id=env.company.pk, actor_id=env.ceo.pk,
                                             target_type="journal_entry", target_id=entry_id,
                                             reason="проверка подключения", idempotency_key=key())
        assert adj.status == "REQUESTED" and adj.kind == "REVERSAL"
        # замена проводки по операции заявки отклоняется обработчиком заявок при утверждении
        from apps.requests import selectors as request_selectors
        assert request_selectors.reversal_handler_connected is True

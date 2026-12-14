"""Сервисы документов: загрузка, выдача, одноразовые ссылки, удаление, регистрация и распределение.

Вызываются внутри транзакции запроса (rls_context). Права проверяются здесь, на сервере.
"""
import datetime as dt
import hashlib
import secrets
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id
from apps.core.ids import uuid7

from . import access, scanners, sniff
from .models import (
    CONFIRMS_RECEIPT_BY_DEFAULT,
    Document,
    DocumentAllocation,
    DownloadLink,
    StoredFile,
    VerificationStatus,
)
from .storage import StorageError, get_storage


def _not_found():
    # Закрытый и несуществующий файл неразличимы.
    return DomainError("not_found", "Не найдено", status=404)


def clean_name(name: str) -> str:
    name = unicodedata.normalize("NFC", (name or "").replace("\\", "/").rsplit("/", 1)[-1])
    name = "".join(ch for ch in name if ch.isprintable()).strip().lstrip(".")
    return name[-255:] or "file"


@dataclass
class UploadResult:
    file: StoredFile
    duplicates: list[StoredFile] = field(default_factory=list)


def upload(user, *, name: str, content: bytes, owner_type: str = "", owner_id=None, document: Document | None = None,
           is_confidential: bool = False, scanner=None) -> UploadResult:
    if not content:
        raise DomainError("file_empty", "Пустой файл", status=422)
    if len(content) > settings.DOCUMENTS_MAX_BYTES:
        raise DomainError("file_too_large", "Файл больше допустимого размера", status=413,
                          details={"max_bytes": settings.DOCUMENTS_MAX_BYTES})
    name = clean_name(name)
    mime = sniff.detect(content)
    if mime is None:
        raise DomainError("file_type_not_allowed", "Разрешены только PDF, JPG, PNG, XLSX и DOCX", status=422)
    if not sniff.extension_matches(mime, name):
        raise DomainError("file_type_mismatch", "Расширение файла не соответствует содержимому", status=422)
    if is_confidential and user.role != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)
    if bool(owner_type) != bool(owner_id):
        raise DomainError("validation_error", "owner_type и owner_id задаются вместе", status=422)
    if owner_type and not access.can_attach(user, owner_type, owner_id):
        raise _not_found()
    if document is not None:
        if not access.can_view_document(user, document):
            raise _not_found()
        is_confidential = is_confidential or document.is_confidential
    av_status = scanners.scan_or_reject(content, scanner)

    file_id = uuid7()
    digest = hashlib.sha256(content).hexdigest()
    key = f"{current_company_id()}/{digest[:2]}/{file_id}"
    storage = get_storage()
    storage.save(key, content)
    try:
        with transaction.atomic():
            stored = StoredFile.objects.create(
                id=file_id, document=document, owner_type=owner_type, owner_id=owner_id, original_name=name,
                storage_key=key, sha256=digest, size=len(content), mime=mime, av_status=av_status,
                is_confidential=is_confidential, uploaded_by=user,
            )
            audit.record("document.file_uploaded", object_type="stored_file", object_id=stored.pk,
                         data={"sha256": digest, "size": len(content), "mime": mime, "owner_type": owner_type,
                               "owner_id": str(owner_id or ""), "av_status": av_status})
    except BaseException:
        storage.delete(key)
        raise
    return UploadResult(stored, duplicates_of(user, stored))


def duplicates_of(user, stored: StoredFile) -> list[StoredFile]:
    """Файлы с тем же содержимым. Совпадение с недоступным пользователю файлом не раскрывается
    (ни признаком, ни счётчиком): полный список видит только CEO."""
    others = StoredFile.objects.filter(sha256=stored.sha256).exclude(pk=stored.pk).select_related("document")
    return [f for f in others if access.can_view_file(user, f)]


def get_file(user, file_id) -> StoredFile:
    try:
        stored = StoredFile.objects.select_related("document").filter(pk=file_id).first()
    except (ValueError, TypeError, DjangoValidationError):
        stored = None
    if stored is None or not access.can_view_file(user, stored):
        if stored is not None:
            audit.record_deferred("security.document_access_denied", object_type="stored_file", object_id=stored.pk)
        raise _not_found()
    return stored


def files_of(user, owner_type: str, owner_id) -> list[StoredFile]:
    """Файлы объекта-владельца. D-23 (канон §1, RBAC_MATRIX «только если роль видит объект-владелец»): если роль
    не видит владельца (чужая заявка, закрытый раздел, неизвестный тип), объекта для неё нет — 404, а не пустой
    список. Исключение не расширяет права: файлы, видимые по другому основанию (через проверенный документ),
    по-прежнему выдаются."""
    rows = StoredFile.objects.filter(owner_type=owner_type, owner_id=owner_id).select_related("document")
    visible = [f for f in rows.order_by("created_at") if access.can_view_file(user, f)]
    if not visible and not access.can_view_owner(user, owner_type, owner_id):
        raise _not_found()
    return visible


def read(user, stored: StoredFile, *, via: str = "api") -> bytes:
    """Содержимое файла. Права проверяются повторно; выдача журналируется (кто получил документ)."""
    if not access.can_view_file(user, stored):
        raise _not_found()
    try:
        data = get_storage().open(stored.storage_key)
    except StorageError as exc:
        raise DomainError("file_unavailable", "Файл недоступен в хранилище", status=503) from exc
    if hashlib.sha256(data).hexdigest() != stored.sha256:
        audit.record_deferred("security.document_integrity_failed", object_type="stored_file", object_id=stored.pk)
        raise DomainError("file_integrity_failed", "Файл повреждён: контрольная сумма не совпадает", status=500)
    audit.record("document.file_downloaded", object_type="stored_file", object_id=stored.pk, data={"via": via})
    return data


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_link(user, stored: StoredFile) -> str:
    """Одноразовая ссылка: действует DOCUMENTS_LINK_TTL_SECONDS, только для этого пользователя, один раз."""
    if not access.can_view_file(user, stored):
        raise _not_found()
    token = secrets.token_urlsafe(32)
    DownloadLink.objects.create(
        file=stored, user=user, token_hash=_token_hash(token),
        expires_at=timezone.now() + dt.timedelta(seconds=settings.DOCUMENTS_LINK_TTL_SECONDS),
    )
    audit.record("document.link_issued", object_type="stored_file", object_id=stored.pk)
    return token


def redeem_link(user, token: str) -> tuple[StoredFile, bytes]:
    link = (DownloadLink.objects.select_for_update(of=("self",)).select_related("file", "file__document")
            .filter(token_hash=_token_hash(token or "")).first())
    if link is None or link.user_id != user.pk or link.used_at is not None or link.expires_at <= timezone.now():
        raise _not_found()
    link.used_at = timezone.now()
    link.save(update_fields=["used_at"])
    return link.file, read(user, link.file, via="link")


def delete_file(user, stored: StoredFile) -> None:
    """Удалить можно только незакреплённый файл: загрузивший или CEO. Закреплённый — неудаляем."""
    if not access.can_view_file(user, stored) or not (user.role == "CEO" or stored.uploaded_by_id == user.pk):
        raise _not_found()
    # D-24: файл зарегистрированного документа не удаляется ни до, ни после проверки — иначе расход
    # признавался бы по документу без скана. Удалить можно только ещё не привязанную к документу загрузку.
    if stored.is_locked or stored.document_id:
        raise DomainError("document_locked", "Документ привязан к проведённой операции и не удаляется", status=409)
    key = stored.storage_key
    audit.record("document.file_deleted", object_type="stored_file", object_id=stored.pk,
                 data={"sha256": stored.sha256, "name": stored.original_name})
    stored.delete()
    transaction.on_commit(lambda: get_storage().delete(key))


def lock_files(*, owner_type: str | None = None, owner_id=None, document: Document | None = None) -> int:
    """Закрепляет файлы объекта при проведении операции. Обратного действия нет (триггер БД)."""
    qs = StoredFile.objects.filter(is_locked=False)
    if document is not None:
        qs = qs.filter(document=document)
    elif owner_type and owner_id:
        qs = qs.filter(owner_type=owner_type, owner_id=owner_id)
    else:
        raise ValueError("нужен document или owner_type + owner_id")
    return qs.update(is_locked=True)


# --- Документы и распределение сумм ------------------------------------------------------------

def register_document(user, *, doc_type: str, doc_date, total_amount: Decimal, currency: str, number: str = "",
                      supplier=None, received_on=None, confirms_receipt: bool | None = None,
                      is_confidential: bool = False, files: tuple[StoredFile, ...] = ()) -> Document:
    if is_confidential and user.role != "CEO":
        raise _not_found()
    if confirms_receipt is None:
        confirms_receipt = doc_type in CONFIRMS_RECEIPT_BY_DEFAULT
    document = Document(
        doc_type=doc_type, number=number.strip(), doc_date=doc_date, total_amount=total_amount, currency_id=currency,
        supplier=supplier, received_on=received_on, confirms_receipt=confirms_receipt,
        is_confidential=is_confidential, uploaded_by=user,
        content_hash=files[0].sha256 if files else "",
    )
    document.full_clean(exclude=["company", "verified_by", "uploaded_by", "supplier"])
    document.save()
    for stored in files:
        if not access.can_view_file(user, stored) or stored.document_id is not None:
            raise _not_found()
        stored.document = document
        stored.is_confidential = stored.is_confidential or is_confidential
        stored.save(update_fields=["document", "is_confidential"])
    audit.record("document.registered", object_type="document", object_id=document.pk,
                 data={"doc_type": doc_type, "number": document.number, "amount": str(total_amount),
                       "currency": currency})
    return document


def similar_documents(user, document: Document) -> list[Document]:
    """Возможные дубликаты: тот же поставщик+номер+дата или то же содержимое. Недоступные не раскрываются."""
    from django.db.models import Q

    cond = Q(pk__in=[])
    if document.content_hash:
        cond |= Q(content_hash=document.content_hash)
    if document.number and document.supplier_id:
        cond |= Q(supplier_id=document.supplier_id, number=document.number, doc_date=document.doc_date)
    rows = Document.objects.filter(cond).exclude(pk=document.pk).prefetch_related("allocations")
    return [d for d in rows if access.can_view_document(user, d)]


def mark_verified(document: Document, *, verified_by, received_on=None) -> Document:
    """Отметка «проверен». Кто вправе проверять и какие проводки следуют — решает вызывающий модуль (requests).

    Для документа, подтверждающего получение, обязательна дата получения (received_on) — дата признания расхода.
    После проверки реквизиты документа неизменяемы, файлы закрепляются.
    """
    document = Document.objects.select_for_update().get(pk=document.pk)
    if document.verification_status != VerificationStatus.REGISTERED:
        raise DomainError("document_not_registered", "Документ уже проверен или отклонён", status=409)
    if received_on is not None:
        document.received_on = received_on
    if document.confirms_receipt and document.received_on is None:
        raise DomainError("received_on_required", "Укажите подтверждённую дату получения товара или услуги", 422)
    document.verification_status = VerificationStatus.VERIFIED
    document.verified_by, document.verified_at = verified_by, timezone.now()
    document.save(update_fields=["received_on", "verification_status", "verified_by", "verified_at"])
    lock_files(document=document)
    audit.record("document.verified", object_type="document", object_id=document.pk,
                 data={"received_on": str(document.received_on or "")})
    return document


def mark_rejected(document: Document, *, rejected_by, reason: str) -> Document:
    if not (reason or "").strip():
        raise DomainError("reason_required", "Укажите причину отклонения", status=422)
    document = Document.objects.select_for_update().get(pk=document.pk)
    if document.verification_status != VerificationStatus.REGISTERED:
        raise DomainError("document_not_registered", "Документ уже проверен или отклонён", status=409)
    if document.allocations.exists():
        raise DomainError("document_has_allocations", "Сначала снимите распределения документа", status=409)
    document.verification_status = VerificationStatus.REJECTED
    document.reject_reason = reason.strip()[:500]
    document.save(update_fields=["verification_status", "reject_reason"])
    audit.record("document.rejected", object_type="document", object_id=document.pk,
                 data={"by": str(rejected_by.pk), "reason": document.reject_reason})
    return document


def allocated_total(document: Document) -> Decimal:
    return document.allocations.aggregate(s=Sum("amount"))["s"] or Decimal("0.00")


def unallocated(document: Document) -> Decimal:
    return document.total_amount - allocated_total(document)


def allocate(document: Document, *, target_type: str, target_id, amount: Decimal, user=None) -> DocumentAllocation:
    """Распределяет часть суммы документа на объект. Один расход не используется дважды:
    сумма распределений не превышает сумму документа (проверка здесь и триггером БД)."""
    document = Document.objects.select_for_update().get(pk=document.pk)
    if document.verification_status == VerificationStatus.REJECTED:
        raise DomainError("document_rejected", "Отклонённый документ не распределяется", status=409)
    amount = Decimal(amount)
    if amount <= 0:
        raise DomainError("validation_error", "Сумма распределения должна быть больше нуля", status=422)
    if allocated_total(document) + amount > document.total_amount:
        raise DomainError("allocation_exceeds_document", "Сумма распределений превышает сумму документа", status=409,
                          details={"available": str(unallocated(document))})
    try:
        with transaction.atomic():
            allocation = DocumentAllocation.objects.create(
                document=document, target_type=target_type, target_id=target_id, amount=amount, created_by=user,
            )
    except IntegrityError as exc:
        raise DomainError("allocation_exists", "Документ уже распределён на этот объект", status=409) from exc
    audit.record("document.allocated", object_type="document", object_id=document.pk,
                 data={"target_type": target_type, "target_id": str(target_id), "amount": str(amount)})
    return allocation


def deallocate(allocation: DocumentAllocation) -> None:
    """Снятие распределения до признания расхода. Допустимость проверяет вызывающий модуль."""
    audit.record("document.deallocated", object_type="document", object_id=allocation.document_id,
                 data={"target_type": allocation.target_type, "target_id": str(allocation.target_id),
                       "amount": str(allocation.amount)})
    allocation.delete()

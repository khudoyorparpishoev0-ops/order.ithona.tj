"""Чтение документов и файлов для других модулей (requests и т. д.).

Все значения берутся из БД сервера: контрольная сумма, результат антивирусной проверки и статус проверки
документа не принимаются от клиента. Недоступный и несуществующий объект неразличимы (NotFound).
"""
import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import NotFound

from . import access
from .models import Document, StoredFile


@dataclass(frozen=True)
class FileInfo:
    id: uuid.UUID
    sha256: str
    size: int
    mime: str
    original_name: str
    av_status: str          # AvStatus: результат антивирусной проверки при загрузке
    is_confidential: bool
    is_locked: bool
    document_id: uuid.UUID | None
    owner_type: str
    owner_id: uuid.UUID | None
    uploaded_by_id: uuid.UUID | None


@dataclass(frozen=True)
class DocumentInfo:
    id: uuid.UUID
    doc_type: str
    number: str
    doc_date: dt.date
    received_on: dt.date | None
    confirms_receipt: bool
    supplier_id: uuid.UUID | None
    currency: str
    total_amount: Decimal
    content_hash: str       # sha256 первого файла документа
    verification_status: str  # REGISTERED / VERIFIED / REJECTED
    verified_by_id: uuid.UUID | None
    verified_at: dt.datetime | None
    is_confidential: bool
    uploaded_by_id: uuid.UUID | None
    files: tuple[FileInfo, ...]


def _file_info(f: StoredFile) -> FileInfo:
    return FileInfo(f.pk, f.sha256, f.size, f.mime, f.original_name, f.av_status, f.is_confidential, f.is_locked,
                    f.document_id, f.owner_type, f.owner_id, f.uploaded_by_id)


def _first(model, pk, *related):
    try:
        qs = model.objects.filter(pk=pk)
        return (qs.select_related(*related) if related else qs).first()
    except (ValueError, TypeError, DjangoValidationError):
        return None


def file_info(user, file_id) -> FileInfo:
    """Файл, доступный пользователю, с серверными sha256 и av_status."""
    stored = _first(StoredFile, file_id, "document")
    if stored is None or not access.can_view_file(user, stored):
        raise NotFound()
    return _file_info(stored)


def document_info(user, document_id) -> DocumentInfo:
    """Документ, доступный пользователю, со статусом проверки, received_on и файлами."""
    doc = _first(Document, document_id)
    if doc is None or not access.can_view_document(user, doc):
        raise NotFound()
    return _document_info(doc)


def system_document_info(document_id) -> DocumentInfo | None:
    """Без проверки прав пользователя — только для сервисов, которые уже проверили права на объект-владельца.

    Компания ограничена контекстом запроса и RLS. Возвращает None, если документа нет.
    """
    doc = _first(Document, document_id)
    return _document_info(doc) if doc else None


def _document_info(doc: Document) -> DocumentInfo:
    files = tuple(_file_info(f) for f in doc.files.order_by("created_at"))
    return DocumentInfo(doc.pk, doc.doc_type, doc.number, doc.doc_date, doc.received_on, doc.confirms_receipt,
                        doc.supplier_id, doc.currency_id, doc.total_amount, doc.content_hash,
                        doc.verification_status, doc.verified_by_id, doc.verified_at, doc.is_confidential,
                        doc.uploaded_by_id, files)


def documents_with_hash(sha256: str, *, exclude_document_id=None) -> list[uuid.UUID]:
    """Идентификаторы документов компании с тем же содержимым (контроль дубликатов; без раскрытия данных)."""
    if not sha256:
        return []
    by_doc = Document.objects.filter(content_hash=sha256).values_list("pk", flat=True)
    by_file = StoredFile.objects.filter(sha256=sha256, document__isnull=False).values_list("document_id", flat=True)
    ids = set(by_doc) | set(by_file)
    ids.discard(exclude_document_id)
    return sorted(ids)


def content_registered(sha256: str, *, exclude_document_id=None) -> bool:
    """Зарегистрировано ли уже содержимое с такой контрольной суммой как документ компании."""
    return bool(documents_with_hash(sha256, exclude_document_id=exclude_document_id))


def files_of_document(document_id) -> tuple[FileInfo, ...]:
    """Файлы документа с серверными sha256 и av_status — для сервисов, уже проверивших права на владельца.

    Компания ограничена контекстом запроса и RLS; документа нет — пустой кортеж.
    """
    info = system_document_info(document_id)
    return info.files if info else ()

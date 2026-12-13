"""A5-04: пакеты импорта истории 2026 — хранение, вложения, подтверждение CEO.

Финансовых правил модуль не задаёт: проводки строит `services.preview`, в книгу их проводит только
`ledger.services.switch_opening_source` (замена временных остатков; атомарно, с резервной копией и сверкой
каждого объекта учёта). Импорт реальных данных — только с отдельного разрешения директора.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.api_errors import DomainError
from apps.core.context import current_role
from apps.counterparties import selectors as cp_sel
from apps.documents import services as documents
from apps.ledger import services as ledger
from apps.projects import selectors as proj_sel
from apps.treasury import selectors as treasury_sel

from . import services as imp
from .models import ImportBatch, ImportBatchStatus, ImportKey

ATTACHMENT_TYPES = (".pdf", ".jpg", ".jpeg", ".png")  # документы истории — как вложения, без OCR-автоматики финансов
UUID_FIELDS = ("money_account_id", "employee_id", "counterparty_id", "project_id", "expense_category_id",
               "payment_request_id", "loan_id")


def _ceo_only():
    if current_role() != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)


class _Lookup:
    """Множество существующих объектов (проверка по id через селекторы владельцев модулей)."""

    def __init__(self, *getters):
        self.getters = getters

    def __contains__(self, value):
        try:
            pk = UUID(str(value))
        except ValueError:
            return False
        return any(g(pk) is not None for g in self.getters)


def _known_accounts(company_id, user_id) -> dict[str, dict]:
    return {str(a.pk): {"code": a.ledger_code, "currency": a.currency,
                        **({"employee_id": str(a.employee_id)} if a.employee_id else {})}
            for a in treasury_sel.visible_accounts(company_id, user_id) if a.is_active}


@transaction.atomic
def create_batch(*, company_id, actor_id, filename: str, content: bytes, mapping: dict) -> ImportBatch:
    """Загрузка → анализ → сопоставление → проверка → дубликаты (в файле и с ранее подтверждёнными) → предпросмотр."""
    _ceo_only()
    header, raw = imp.parse(content, filename)
    rows = imp.validate(raw, imp.map_columns(header, mapping), known_accounts=_known_accounts(company_id, actor_id),
                        known_counterparties=_Lookup(cp_sel.get_customer, cp_sel.get_supplier),
                        known_projects=_Lookup(proj_sel.get_project))
    imp.mark_duplicates(rows, set(ImportKey.objects.values_list("key", flat=True)))
    preview = imp.preview(rows, known_accounts=_known_accounts(company_id, actor_id))
    preview["errors"] = [list(e) for e in preview["errors"]]
    preview["row_keys"] = [r.data["dedup_key"] for r in rows if r.ok]
    try:
        with transaction.atomic():
            return ImportBatch.objects.create(
                company_id=company_id, filename=filename[:255], file_sha256=hashlib.sha256(content).hexdigest(),
                mapping=mapping, preview=preview, rows_total=len(rows), errors_total=len(preview["errors"]),
                created_by_id=actor_id)
    except IntegrityError as exc:  # тот же файл уже загружен (повторный импорт)
        raise DomainError("import_file_already_loaded", "Этот файл уже загружен", status=409) from exc


def _get(batch_id, *, lock=False) -> ImportBatch:
    _ceo_only()
    qs = ImportBatch.objects.select_for_update() if lock else ImportBatch.objects
    batch = qs.filter(pk=batch_id).first()
    if batch is None:
        raise DomainError("not_found", "Не найдено", status=404)
    return batch


def get_batch(batch_id) -> ImportBatch:
    return _get(batch_id)


def list_batches():
    _ceo_only()
    return ImportBatch.objects.order_by("-created_at")


def _editable(batch: ImportBatch):
    if batch.status != ImportBatchStatus.PREVIEWED:
        raise DomainError("import_batch_not_editable", "Пакет уже подтверждён или отменён", status=409)


@transaction.atomic
def add_attachment(user, *, batch_id, name: str, content: bytes):
    """Документ истории (PDF/изображение) — конфиденциальное вложение через documents (антивирус, лимиты)."""
    batch = _get(batch_id, lock=True)
    _editable(batch)
    if not name.lower().endswith(ATTACHMENT_TYPES):
        raise DomainError("attachment_type_not_allowed", "Вложение пакета — только PDF или изображение", status=422)
    stored = documents.upload(user, name=name, content=content, owner_type="import_batch", owner_id=batch.pk,
                              is_confidential=True).file
    batch.attachments = [*batch.attachments, str(stored.pk)]
    batch.save(update_fields=["attachments"])
    return stored


@transaction.atomic
def cancel_batch(*, batch_id) -> ImportBatch:
    batch = _get(batch_id, lock=True)
    _editable(batch)
    batch.status = ImportBatchStatus.CANCELLED
    batch.save(update_fields=["status"])
    return batch


def _line(raw: dict) -> ledger.Line:
    kw = dict(raw)
    kw["amount"] = Decimal(kw["amount"])
    for f in ("fx_rate", "amount_base"):
        if kw.get(f) is not None:
            kw[f] = Decimal(kw[f])
    if kw.get("fx_rate_date"):
        kw["fx_rate_date"] = dt.date.fromisoformat(kw["fx_rate_date"])
    for f in UUID_FIELDS:
        if kw.get(f):
            kw[f] = UUID(str(kw[f]))
    return ledger.Line(**kw)


def to_ledger_entries(entries: list[dict]) -> list[dict]:
    """JSON предпросмотра → аргументы post_entry (Decimal, date, UUID). Значения не пересчитываются."""
    out = []
    for e in entries:
        x = {**e, "entry_date": dt.date.fromisoformat(e["entry_date"]), "lines": [_line(ln) for ln in e["lines"]]}
        if e.get("fact_date"):
            x["fact_date"] = dt.date.fromisoformat(e["fact_date"])
        out.append(x)
    return out


@transaction.atomic
def confirm_batch(*, company_id, actor_id, batch_id, reason: str, backup_reference: str,
                  idempotency_key: str) -> ImportBatch:
    """Подтверждение CEO: замена временных остатков исторической цепочкой одной транзакцией.

    Любая ошибка (несходящиеся остатки, отсутствие резервной копии, режим источника) откатывает всё —
    статус пакета и ключи дубликатов не меняются.
    """
    batch = _get(batch_id, lock=True)
    if batch.status == ImportBatchStatus.CONFIRMED:
        return batch  # повтор подтверждения — без второй замены (книга идемпотентна по ключу)
    _editable(batch)
    if not batch.preview.get("ok"):
        raise DomainError("import_batch_has_errors", "В пакете есть ошибки; частичный импорт запрещён",
                          status=422, details={"errors": batch.preview.get("errors", [])})
    ledger.switch_opening_source(
        company_id=company_id, actor_id=actor_id, historical_entries=to_ledger_entries(
            batch.preview["historical_entries"]), import_batch_id=batch.pk, idempotency_key=idempotency_key,
        reason=reason, backup_reference=backup_reference)
    ImportKey.objects.bulk_create([ImportKey(company_id=company_id, key=k, batch=batch)
                                   for k in batch.preview.get("row_keys", [])])
    batch.status, batch.confirmed_by_id, batch.confirmed_at = ImportBatchStatus.CONFIRMED, actor_id, timezone.now()
    batch.save(update_fields=["status", "confirmed_by", "confirmed_at"])
    return batch

"""REST API мастера импорта истории 2026 — раздел только для CEO (остальным ролям 404)."""
import base64
import binascii

from rest_framework import serializers

from apps.core.api_errors import DomainError
from apps.ledger.api.common import Base, ceo_idempotent, ceo_or_404, ctx, idem, ok, page, step_up, valid

from .. import batches


class BatchIn(serializers.Serializer):
    filename = serializers.CharField(max_length=255)
    content_base64 = serializers.CharField()
    mapping = serializers.DictField(child=serializers.CharField(max_length=100))


class AttachmentIn(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    content_base64 = serializers.CharField()


class ConfirmIn(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)
    backup_reference = serializers.CharField(max_length=255)


def _bytes(b64: str) -> bytes:
    try:
        return base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DomainError("validation_error", "Файл должен быть в base64", status=400) from exc


def batch_out(b, detail=False):
    data = {"id": str(b.pk), "filename": b.filename, "status": b.status, "rows_total": b.rows_total,
            "errors_total": b.errors_total, "created_at": b.created_at.isoformat(),
            "confirmed_at": b.confirmed_at.isoformat() if b.confirmed_at else None,
            "attachments": list(b.attachments)}
    if detail:
        p = b.preview
        data["preview"] = {k: p.get(k) for k in ("ok", "errors", "historical_entries", "closing_by_account",
                                                 "unconfirmed", "rows")}
    return data


class BatchesView(Base):
    def get(self, request):
        ceo_or_404()
        return page(request, batches.list_batches(), batch_out)

    @ceo_idempotent
    def post(self, request):
        idem(request)
        d = valid(BatchIn, request)
        b = batches.create_batch(**ctx(request), filename=d["filename"], content=_bytes(d["content_base64"]),
                                 mapping=d["mapping"])
        return ok(batch_out(b, detail=True), status=201)


class BatchView(Base):
    def get(self, request, pk):
        ceo_or_404()
        return ok(batch_out(batches.get_batch(pk), detail=True))


class BatchAttachmentView(Base):
    @ceo_idempotent
    def post(self, request, pk):
        idem(request)
        d = valid(AttachmentIn, request)
        f = batches.add_attachment(request.user, batch_id=pk, name=d["name"], content=_bytes(d["content_base64"]))
        return ok({"file_id": str(f.pk)}, status=201)


class BatchConfirmView(Base):
    @ceo_idempotent
    def post(self, request, pk):
        step_up(request, self)
        key = idem(request)
        d = valid(ConfirmIn, request)
        b = batches.confirm_batch(**ctx(request), batch_id=pk, reason=d["reason"],
                                  backup_reference=d["backup_reference"], idempotency_key=f"import-confirm:{key}")
        return ok(batch_out(b, detail=True))


class BatchCancelView(Base):
    @ceo_idempotent
    def post(self, request, pk):
        idem(request)
        return ok(batch_out(batches.cancel_batch(batch_id=pk)))

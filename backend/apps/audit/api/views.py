"""Чтение журнала аудита. Только генеральный директор; остальным ролям ресурс не существует (404)."""
import datetime as dt
import re
import uuid

from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services
from apps.audit.models import AuditEvent
from apps.core.api_errors import DomainError
from apps.core.timeutils import BUSINESS_TZ
from apps.identity.permissions import IsCEO

_SECRET_KEY = re.compile(r"pass|secret|token|code|otp|key|hash|credential", re.IGNORECASE)
MAX_LIMIT = 200


def redact(value):
    """Значения полей, похожих на секреты, наружу не отдаются, даже если модуль записал их по ошибке."""
    if isinstance(value, dict):
        return {k: ("***" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def _day(raw, name):
    try:
        return dt.date.fromisoformat(raw)
    except ValueError as exc:
        raise DomainError("validation_error", f"Некорректная дата: {name}", 422) from exc


def _int(raw, name, default, low, high):
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise DomainError("validation_error", f"Некорректное число: {name}", 422) from exc
    return max(low, min(high, value))


class AuditEventListView(APIView):
    permission_classes = [IsCEO]

    def get(self, request):
        q = request.query_params
        rows = AuditEvent.objects.filter(company_id=request.user.company_id)
        if q.get("action"):
            rows = rows.filter(action__startswith=q["action"])
        if q.get("object_type"):
            rows = rows.filter(object_type=q["object_type"])
        if q.get("object_id"):
            rows = rows.filter(object_id=q["object_id"])
        if q.get("actor_id"):
            try:
                rows = rows.filter(actor_id=uuid.UUID(q["actor_id"]))
            except ValueError as exc:
                raise DomainError("validation_error", "Некорректный actor_id", 422) from exc
        if q.get("date_from"):
            start = dt.datetime.combine(_day(q["date_from"], "date_from"), dt.time.min, tzinfo=BUSINESS_TZ)
            rows = rows.filter(created_at__gte=start)
        if q.get("date_to"):
            end = dt.datetime.combine(_day(q["date_to"], "date_to") + dt.timedelta(days=1), dt.time.min,
                                      tzinfo=BUSINESS_TZ)
            rows = rows.filter(created_at__lt=end)
        limit = _int(q.get("limit"), "limit", 50, 1, MAX_LIMIT)
        offset = _int(q.get("offset"), "offset", 0, 0, 10**9)
        total = rows.count()
        page = rows.order_by("-seq")[offset:offset + limit]
        return Response({
            "count": total, "limit": limit, "offset": offset,
            "results": [
                {
                    "id": str(ev.pk), "seq": ev.seq, "created_at": ev.created_at.isoformat(),
                    "actor_id": str(ev.actor_id) if ev.actor_id else None, "actor_role": ev.actor_role,
                    "action": ev.action, "object_type": ev.object_type, "object_id": ev.object_id,
                    "data": redact(ev.data), "ip": ev.ip,
                }
                for ev in page
            ],
        })


class AuditIntegrityView(APIView):
    """Проверка хеш-цепочки журнала своей компании (пересчёт на сервере)."""

    permission_classes = [IsCEO]

    def get(self, request):
        check = services.verify_chain(request.user.company_id)
        return Response({"ok": check.ok, "checked": check.checked, "broken_seq": check.broken_seq,
                         "checked_at": timezone.now().isoformat()})

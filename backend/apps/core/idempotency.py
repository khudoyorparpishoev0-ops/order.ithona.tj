"""Общее хранилище идемпотентности командных POST.

    class PayView(APIView):
        @idempotent
        def post(self, request, pk): ...

Повтор с тем же ключом и тем же запросом возвращает сохранённый ответ (команда второй раз
не выполняется); тот же ключ с другим запросом — 409 idempotency_key_reused. Запись создаётся
в транзакции команды: если команда откатилась, ключ свободен и повтор выполнит её заново.
Одновременные запросы с одним ключом выстраиваются в очередь (advisory lock до конца транзакции).
"""
import functools
import hashlib
import json
import zlib

from django.db import connection
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from .api_errors import DomainError
from .api_helpers import idempotency_key
from .context import current_company_id, current_user_id
from .models import IdempotencyRecord

REPLAY_HEADER = "Idempotent-Replay"


def fingerprint(method: str, path: str, user_id, body) -> str:
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{method}\n{path}\n{user_id}\n{canonical}".encode()).hexdigest()


def _lock(company_id, key: str) -> None:
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", [zlib.crc32(f"idem:{company_id}:{key}".encode())])


def lookup(key: str, fp: str) -> IdempotencyRecord | None:
    """Блокирует ключ до конца транзакции и возвращает сохранённую запись (или None)."""
    if current_company_id() is None:
        raise DomainError("no_company_context", "Нет контекста компании", status=403)
    _lock(current_company_id(), key)
    record = IdempotencyRecord.objects.filter(key=key).first()
    if record is not None and record.fingerprint != fp:
        raise DomainError(
            "idempotency_key_reused", "Ключ идемпотентности уже использован для другого запроса", status=409
        )
    return record


def store(key: str, fp: str, status: int, body) -> IdempotencyRecord:
    return IdempotencyRecord.objects.create(
        key=key, fingerprint=fp, response_status=status, response_body=body, created_by_id=current_user_id()
    )


def idempotent(method):
    """Декоратор метода DRF-представления (post/put/patch/delete)."""

    @functools.wraps(method)
    def wrapper(self, request, *args, **kwargs):
        key = idempotency_key(request)
        fp = fingerprint(request.method, request.path, getattr(request.user, "pk", None), request.data)
        record = lookup(key, fp)
        if record is not None:
            response = Response(record.response_body, status=record.response_status)
            response[REPLAY_HEADER] = "true"
            return response
        response = method(self, request, *args, **kwargs)
        if 200 <= response.status_code < 300:
            body = json.loads(JSONRenderer().render(response.data)) if response.data is not None else None
            store(key, fp, response.status_code, body)
        return response

    return wrapper

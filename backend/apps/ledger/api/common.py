"""Общие помощники REST API финансового ядра (ledger, treasury, adjustments)."""
import functools
from decimal import Decimal

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_errors import DomainError
from apps.core.context import current_role
from apps.core.idempotency import idempotent  # noqa: F401 — реэкспорт: повтор команды отдаёт сохранённый ответ
from apps.identity.permissions import FullSession, RequiresFreshMFA

MAX_PAGE = 200


def out(data):
    """Деньги и курсы уходят клиенту строками: float в финансовых данных запрещён."""
    if isinstance(data, Decimal):
        return format(data, "f")
    if isinstance(data, dict):
        return {k: out(v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [out(v) for v in data]
    return data


def ok(data, status=200):
    return Response(out(data), status=status)


def idem(request) -> str:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key:
        raise DomainError("idempotency_key_required", "Требуется заголовок Idempotency-Key", status=400)
    return key[:150]


def valid(cls, request):
    ser = cls(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def page(request, qs, fn):
    try:
        limit = min(max(int(request.query_params.get("limit", 50)), 1), MAX_PAGE)
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except ValueError as exc:
        raise DomainError("validation_error", "Неверные параметры страницы", status=400) from exc
    return ok({"results": [fn(o) for o in qs[offset:offset + limit]], "limit": limit, "offset": offset})


def ctx(request):
    return {"company_id": request.user.company_id, "actor_id": request.user.pk}


def ceo_or_404():
    """Раздел только для директора: остальным ролям он не существует (канон: 404, а не 403)."""
    if current_role() != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)


def step_up(request, view):
    """Чувствительная команда (⚑): нужен свежий код второго фактора. Вызывать после проверки роли."""
    perm = RequiresFreshMFA()
    if not perm.has_permission(request, view):
        raise DomainError(perm.code, perm.message, status=403)


class Base(APIView):
    permission_classes = [FullSession]


def ceo_idempotent(method):
    """Команда директора с повтором по ключу: роль проверяется до идемпотентности (для остальных ролей — 404)."""
    inner = idempotent(method)

    @functools.wraps(method)
    def wrapper(self, request, *args, **kwargs):
        ceo_or_404()
        return inner(self, request, *args, **kwargs)

    return wrapper

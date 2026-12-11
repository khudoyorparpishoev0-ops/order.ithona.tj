"""Общие элементы API модулей AGENT-03: закрытый ресурс отвечает 404, ключ идемпотентности обязателен."""
from rest_framework.exceptions import NotAuthenticated, NotFound
from rest_framework.permissions import BasePermission

from apps.core.api_errors import DomainError
from apps.identity.permissions import has_full_session

ALL_ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


def roles_or_404(*roles):
    """Канон: ресурс, закрытый для роли, для неё не существует (404, а не 403)."""
    allowed = frozenset(roles)

    class _RolesOr404(BasePermission):
        def has_permission(self, request, view):
            if not has_full_session(request):
                raise NotAuthenticated()
            if request.user.role not in allowed:
                raise NotFound()
            return True

    return _RolesOr404


def method_roles(mapping):
    """Права по методу: {"GET": (...), "POST": (...)}. Метод, закрытый для роли, отвечает 404."""

    class _MethodRoles(BasePermission):
        def has_permission(self, request, view):
            if not has_full_session(request):
                raise NotAuthenticated()
            if request.user.role not in mapping.get(request.method, ()):
                raise NotFound()
            return True

    return _MethodRoles


def idempotency_key(request) -> str:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key or len(key) > 128:
        raise DomainError("idempotency_key_required", "Нужен заголовок Idempotency-Key", status=400)
    return key


def get_or_404(queryset, pk):
    obj = queryset.filter(pk=pk).first()
    if obj is None:
        raise NotFound()
    return obj

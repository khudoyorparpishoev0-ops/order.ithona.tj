"""Общие помощники API для всех модулей.

Канон: ресурс, закрытый для роли, для неё не существует — ответ 404, а не 403.
Командные POST обязаны нести заголовок Idempotency-Key (см. apps.core.idempotency).
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import NotAuthenticated, NotFound
from rest_framework.permissions import BasePermission

from .api_errors import DomainError
from .hidden import HiddenFromRole

ALL_ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


def _full_session(request) -> bool:
    from apps.identity.permissions import has_full_session

    return has_full_session(request)


def roles_or_404(*roles):
    """permission_classes = [roles_or_404("CEO", "ACCOUNTANT")] — остальным ролям ресурс «не существует»."""
    allowed = frozenset(roles)
    unknown = allowed - set(ALL_ROLES)
    if unknown:
        raise ValueError(f"Неизвестные роли: {unknown}")

    class _RolesOr404(BasePermission):
        allowed_roles = allowed

        def has_permission(self, request, view):
            if not _full_session(request):
                raise NotAuthenticated()
            if request.user.role not in allowed:
                raise HiddenFromRole()
            return True

    return _RolesOr404


def method_roles(mapping):
    """Права по методу: {"GET": (...), "POST": (...)}. Метод, закрытый для роли, отвечает 404."""
    frozen = {method: frozenset(roles) for method, roles in mapping.items()}

    class _MethodRoles(BasePermission):
        roles_by_method = frozen

        def has_permission(self, request, view):
            if not _full_session(request):
                raise NotAuthenticated()
            if request.user.role not in frozen.get(request.method, ()):
                raise HiddenFromRole()
            return True

    return _MethodRoles


def idempotency_key(request) -> str:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key or len(key) > 128:
        raise DomainError("idempotency_key_required", "Нужен заголовок Idempotency-Key", status=400)
    return key


def get_or_404(queryset, pk):
    """Объект из набора, уже ограниченного правами; чужой и несуществующий неразличимы."""
    try:
        obj = queryset.filter(pk=pk).first()
    except (ValueError, TypeError, DjangoValidationError):
        obj = None
    if obj is None:
        raise NotFound()
    return obj

from django.conf import settings
from rest_framework.permissions import BasePermission

from .models import Role

MFA_SESSION_KEY = "mfa_ok"


def has_full_session(request) -> bool:
    user = request.user
    if not (user and user.is_authenticated and user.is_active):
        return False
    return (not settings.MFA_REQUIRED) or request.session.get(MFA_SESSION_KEY) is True


class DenyByDefault(BasePermission):
    """Право по умолчанию: запрещено. View обязан объявить permission_classes явно."""

    def has_permission(self, request, view):
        return False


class IsAuthenticatedAny(BasePermission):
    """Пароль проверен, второй фактор может быть ещё не пройден (только для /auth/*)."""

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_active)


class FullSession(BasePermission):
    """Полноценная сессия: пароль + второй фактор."""

    def has_permission(self, request, view):
        return has_full_session(request)


def HasRole(*roles: str):  # noqa: N802 — фабрика классов
    unknown = set(roles) - set(Role.values)
    if unknown:
        raise ValueError(f"Неизвестные роли: {unknown}")

    class _HasRole(FullSession):
        allowed_roles = frozenset(roles)

        def has_permission(self, request, view):
            return super().has_permission(request, view) and request.user.role in self.allowed_roles

    _HasRole.__name__ = "HasRole_" + "_".join(sorted(roles))
    return _HasRole


IsCEO = HasRole(Role.CEO)

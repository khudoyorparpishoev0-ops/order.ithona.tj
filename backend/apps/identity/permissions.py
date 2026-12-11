import time

from django.conf import settings
from django.utils import timezone
from rest_framework.permissions import BasePermission

from apps.core.hidden import HiddenFromRole

from .models import Role

MFA_SESSION_KEY = "mfa_ok"
MFA_AT_SESSION_KEY = "mfa_at"


def has_full_session(request) -> bool:
    user = request.user
    if not (user and user.is_authenticated and user.is_active):
        return False
    if user.must_change_password:  # временный пароль: сначала смена (POST /auth/change-password)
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
            if not super().has_permission(request, view):
                return False  # нет полноценной сессии — 403, как на любом защищённом маршруте
            if request.user.role not in self.allowed_roles:
                # Канон: ресурс, закрытый для роли, для неё не существует — 404, неотличимо от отсутствующего.
                raise HiddenFromRole()
            return True

    _HasRole.__name__ = "HasRole_" + "_".join(sorted(roles))
    return _HasRole


IsCEO = HasRole(Role.CEO)


def has_fresh_mfa(request) -> bool:
    at = request.session.get(MFA_AT_SESSION_KEY)
    return bool(at) and (time.time() - float(at)) <= settings.MFA_FRESH_SECONDS


class RequiresFreshMFA(FullSession):
    """Чувствительная команда: нужен свежий код второго фактора (step-up, POST /auth/2fa/step-up).

    В период охлаждения после аварийного восстановления доступа такие команды запрещены.
    Использование: permission_classes = [IsCEO, RequiresFreshMFA].
    """

    message = "Требуется повторное подтверждение вторым фактором"
    code = "mfa_step_up_required"

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        locked = request.user.sensitive_locked_until
        if locked and locked > timezone.now():
            self.message, self.code = "Действует период охлаждения после восстановления доступа", "recovery_cooldown"
            return False
        self.message, self.code = type(self).message, type(self).code
        return has_fresh_mfa(request)

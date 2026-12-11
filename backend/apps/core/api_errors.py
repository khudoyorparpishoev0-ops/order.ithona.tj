from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler

from .hidden import HiddenFromRole


class DomainError(exceptions.APIException):
    """Бизнес-ошибка с машинным кодом: raise DomainError("insufficient_funds", "…", status=409)."""

    def __init__(self, code: str, message: str = "", status: int = 422, details=None):
        self.status_code = status
        self.code = code
        self.details = details
        super().__init__(detail=message or code, code=code)


def exception_handler(exc, context):
    """Единый формат: {"error": {"code", "message", "details"}}. Ошибка откатывает транзакцию запроса."""
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(exc.messages)
    response = drf_handler(exc, context)
    if response is None:
        return None
    request = context.get("request") if context else None
    django_request = getattr(request, "_request", request)
    # Откатываем только транзакцию, открытую RequestContextMiddleware для этого запроса.
    if getattr(django_request, "fin_atomic", False) and connection.in_atomic_block:
        transaction.set_rollback(True)
    if (response.status_code == 403 or isinstance(exc, HiddenFromRole)) and django_request is not None:
        _report_denied(django_request, context)
    if isinstance(exc, DomainError):
        code, message, details = exc.code, str(exc.detail), exc.details
    elif isinstance(exc, exceptions.ValidationError):
        code, message, details = "validation_error", "Ошибка проверки данных", response.data
    else:
        codes = exc.get_codes() if hasattr(exc, "get_codes") else None
        code = codes if isinstance(codes, str) else getattr(exc, "default_code", "error")
        message = str(getattr(exc, "detail", exc))
        details = None
    return Response({"error": {"code": code, "message": message, "details": details}}, status=response.status_code)


def _report_denied(request, context) -> None:
    """Отказ в доступе пишется в аудит вне откатываемой транзакции запроса."""
    from apps.audit import services as audit

    from .http import client_ip

    user = getattr(request, "user", None)
    authed = bool(user and user.is_authenticated)
    view = context.get("view") if context else None
    audit.record_deferred(
        "security.access_denied",
        company_id=user.company_id if authed else None,
        actor_id=user.pk if authed else None,
        actor_role=user.role if authed else "",
        object_type="endpoint",
        data={"method": request.method, "path": request.path[:200], "view": type(view).__name__ if view else ""},
        ip=client_ip(request),
    )

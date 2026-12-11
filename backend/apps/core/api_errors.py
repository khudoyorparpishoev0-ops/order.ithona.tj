from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler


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
    if isinstance(exc, DomainError):
        code, message, details = exc.code, str(exc.detail), exc.details
    elif isinstance(exc, exceptions.ValidationError):
        code, message, details = "validation_error", "Ошибка проверки данных", response.data
    else:
        code = getattr(exc, "default_code", "error")
        message = str(getattr(exc, "detail", exc))
        details = None
    return Response({"error": {"code": code, "message": message, "details": details}}, status=response.status_code)

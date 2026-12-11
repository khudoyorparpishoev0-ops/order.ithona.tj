from .rls import rls_context


class RequestContextMiddleware:
    """Для аутентифицированного запроса открывает транзакцию с контекстом компании/пользователя/роли.

    Контекст берётся из сессии; company_id от клиента не принимается.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return self.get_response(request)
        with rls_context(user.company_id, user.pk, user.role):
            request.fin_atomic = True
            return self.get_response(request)

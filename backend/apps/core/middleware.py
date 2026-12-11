from . import after_request
from .rls import rls_context


class RequestContextMiddleware:
    """Каждый запрос API выполняется в транзакции под ролью приложения (без SUPERUSER/BYPASSRLS).

    Для аутентифицированного запроса контекст компании/пользователя/роли берётся из сессии;
    company_id от клиента не принимается. Анонимный запрос получает пустой контекст: строки,
    защищённые RLS, ему не видны. Отложенные действия (журнал отказов) выполняются после транзакции.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        token = after_request.begin()
        try:
            if user is not None and user.is_authenticated:
                ctx = rls_context(user.company_id, user.pk, user.role)
            else:
                ctx = rls_context(None, None, None)
            with ctx:
                request.fin_atomic = True
                return self.get_response(request)
        finally:
            after_request.flush(token)


class SecurityHeadersMiddleware:
    """API отдаёт только JSON: запрещаем встраивание, исполнение и кеширование ответов."""

    HEADERS = {
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        for name, value in self.HEADERS.items():
            response.headers.setdefault(name, value)
        return response

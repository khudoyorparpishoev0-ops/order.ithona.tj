from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse

from apps.core.http import client_ip

from . import ratelimit, sessions


class SessionGuardMiddleware:
    """Сессия действительна, только если зарегистрирована при входе, не завершена и не простаивала.

    Заблокированный пользователь и принудительно завершённая сессия теряют доступ на следующем запросе.
    Стоит после AuthenticationMiddleware и до RequestContextMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            if not user.is_active or not sessions.validate(request):
                logout(request)
        return self.get_response(request)


class AnonymousRateLimitMiddleware:
    """Ограничение частоты анонимных запросов к API — до проверки прав.

    DRF проверяет права раньше троттлинга, поэтому отказ анонимному клиенту (401/403/404) сам по себе
    не ограничивался. Здесь каждый запрос без действующей сессии считается по адресу клиента;
    сверх лимита — 429 без обращения к представлению. Стоит после SessionGuardMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if request.path.startswith("/api/") and not (user is not None and user.is_authenticated):
            ident = client_ip(request) or "-"
            if ratelimit.hit("anon-api", ident, settings.ANON_API_RATE_WINDOW) > settings.ANON_API_RATE_LIMIT:
                response = JsonResponse(
                    {"error": {"code": "throttled", "message": "Слишком много запросов. Повторите позже.",
                               "details": None}},
                    status=429,
                )
                response["Retry-After"] = str(settings.ANON_API_RATE_WINDOW)
                return response
        return self.get_response(request)

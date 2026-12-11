from django.contrib.auth import logout

from . import sessions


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

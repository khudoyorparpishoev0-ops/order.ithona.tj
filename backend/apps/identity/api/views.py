from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.identity.permissions import MFA_SESSION_KEY, IsAuthenticatedAny, has_full_session

from .serializers import LoginSerializer, MeSerializer


def _client_ip(request):
    return request.META.get("REMOTE_ADDR")


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    def get(self, request):
        return Response({"detail": "ok"})


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    """Шаг 1 входа: пароль. Полноценной сессии не даёт, пока не пройден второй фактор."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    def post(self, request):
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        email = data.validated_data["email"].lower()
        user = authenticate(request, username=email, password=data.validated_data["password"])
        if user is None or not user.is_active:
            audit.record("auth.login_failed", object_type="user", data={"email": email}, ip=_client_ip(request))
            # Одинаковый ответ для «нет пользователя» и «неверный пароль».
            raise DomainError("invalid_credentials", "Неверный адрес или пароль", status=401)
        login(request, user)
        request.session[MFA_SESSION_KEY] = not settings.MFA_REQUIRED
        audit.record(
            "auth.password_ok",
            company_id=user.company_id,
            actor_id=user.pk,
            actor_role=user.role,
            object_type="user",
            object_id=user.pk,
            ip=_client_ip(request),
        )
        return Response({"user": MeSerializer(user).data, "mfa_required": settings.MFA_REQUIRED})


class LogoutView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        logout(request)
        return Response(status=204)


class MeView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def get(self, request):
        return Response({"user": MeSerializer(request.user).data, "full_session": has_full_session(request)})

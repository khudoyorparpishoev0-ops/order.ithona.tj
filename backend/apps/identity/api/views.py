import time

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.core import after_request, rls
from apps.core.api_errors import DomainError
from apps.core.http import client_ip, user_agent
from apps.identity import backends, mfa, ratelimit, sessions, users
from apps.identity.models import LoginAttempt, User, UserSession
from apps.identity.permissions import (
    MFA_AT_SESSION_KEY,
    MFA_SESSION_KEY,
    FullSession,
    IsAuthenticatedAny,
    IsCEO,
    RequiresFreshMFA,
    has_fresh_mfa,
    has_full_session,
)

from . import serializers as s


def _attempt(request, *, email, user, stage, success, reason="", deferred=False):
    """Журнал входов. Отказы пишутся отложенно — ответ с ошибкой откатывает транзакцию запроса."""
    row = {"email": email[:254], "user": user, "stage": stage, "success": success, "reason": reason,
           "ip": client_ip(request), "user_agent": user_agent(request)}
    if deferred:
        after_request.defer(lambda: LoginAttempt.objects.create(**row))
    else:
        LoginAttempt.objects.create(**row)


def _grant_mfa(request):
    request.session[MFA_SESSION_KEY] = True
    request.session[MFA_AT_SESSION_KEY] = time.time()
    sessions.rotate(request, mfa_passed=True)


def _valid(serializer_cls, request):
    data = serializer_cls(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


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
        data = _valid(s.LoginSerializer, request)
        email, ip = data["email"].lower(), client_ip(request)
        ratelimit.check_login(ip, email)
        user = authenticate(request, username=email, password=data["password"])
        if user is None or not user.is_active:
            ratelimit.login_failed(ip, email)
            known = backends.find_by_email(email)
            _attempt(request, email=email, user=known, stage="PASSWORD", success=False,
                     reason="invalid_credentials", deferred=True)
            audit.record_deferred("auth.login_failed", object_type="user", data={"email": email}, ip=ip)
            # Одинаковый ответ для «нет пользователя», «неверный пароль» и «заблокирован».
            raise DomainError("invalid_credentials", "Неверный адрес или пароль", status=401)
        ratelimit.login_succeeded(email)
        # Контекст компании — до login(): запись last_login идёт уже под RLS своей компании.
        rls.set_db_context(user.company_id, user.pk, user.role)
        login(request, user)
        request.session[MFA_SESSION_KEY] = not settings.MFA_REQUIRED
        if not settings.MFA_REQUIRED:
            request.session[MFA_AT_SESSION_KEY] = time.time()
        sessions.register(request, user)
        _attempt(request, email=email, user=user, stage="PASSWORD", success=True)
        audit.record("auth.password_ok", object_type="user", object_id=user.pk, ip=ip)
        return Response({
            "user": s.MeSerializer(user).data,
            "mfa_required": settings.MFA_REQUIRED,
            "mfa_enrolled": mfa.is_enrolled(user),
        })


class LogoutView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        row = sessions.current(request)
        if row:
            sessions.end(row, "logout")
        audit.record("auth.logout", object_type="user", object_id=request.user.pk, ip=client_ip(request))
        logout(request)
        return Response(status=204)


class MeView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def get(self, request):
        return Response({
            "user": s.MeSerializer(request.user).data,
            "full_session": has_full_session(request),
            "mfa_enrolled": mfa.is_enrolled(request.user),
            "mfa_fresh": has_fresh_mfa(request),
        })


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        data = _valid(s.ChangePasswordSerializer, request)
        user = request.user
        ratelimit.check_mfa(user.pk)
        if not user.check_password(data["current_password"]):
            ratelimit.mfa_failed(user.pk)
            raise DomainError("invalid_credentials", "Неверный текущий пароль", status=401)
        if data["current_password"] == data["new_password"]:
            raise DomainError("validation_error", "Новый пароль должен отличаться от текущего", status=422)
        validate_password(data["new_password"], user)
        user.set_password(data["new_password"])
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        row = sessions.current(request)
        update_session_auth_hash(request, user)  # меняет ключ сессии
        sessions.rebind(request, row)
        sessions.end_all(user, "password_changed", except_id=row.pk if row else None)
        audit.record("auth.password_changed", object_type="user", object_id=user.pk, ip=client_ip(request))
        return Response(status=204)


class MFASetupView(APIView):
    """Привязка второго фактора: выдаёт секрет (один раз). В БД секрет хранится зашифрованным."""

    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        result = mfa.begin_enrollment(request.user)
        audit.record("auth.mfa_setup_started", object_type="user", object_id=request.user.pk, ip=client_ip(request))
        return Response(result)


class MFAConfirmView(APIView):
    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        code = _valid(s.CodeSerializer, request)["code"]
        try:
            codes = mfa.confirm_enrollment(request.user, code)
        except DomainError as exc:
            _mfa_failure(request, exc)
            raise
        _grant_mfa(request)
        _attempt(request, email=request.user.email, user=request.user, stage="MFA", success=True, reason="enrolled")
        audit.record("auth.mfa_enrolled", object_type="user", object_id=request.user.pk, ip=client_ip(request))
        return Response({"recovery_codes": codes, "full_session": has_full_session(request)})


def _mfa_failure(request, exc: DomainError) -> None:
    user = request.user
    _attempt(request, email=user.email, user=user, stage="MFA", success=False, reason=exc.code, deferred=True)
    audit.record_deferred("auth.mfa_failed", object_type="user", object_id=user.pk, data={"reason": exc.code},
                          ip=client_ip(request))


class MFAVerifyView(APIView):
    """Шаг 2 входа: код TOTP или одноразовый резервный код. Только после него сессия полноценная."""

    permission_classes = [IsAuthenticatedAny]

    def post(self, request):
        data = _valid(s.VerifySerializer, request)
        user = request.user
        try:
            if data.get("code"):
                mfa.verify_totp(user, data["code"])
                method = "totp"
            else:
                mfa.use_recovery_code(user, data["recovery_code"])
                method = "recovery_code"
        except DomainError as exc:
            _mfa_failure(request, exc)
            raise
        _grant_mfa(request)
        _attempt(request, email=user.email, user=user, stage="MFA", success=True, reason=method)
        audit.record("auth.mfa_ok", object_type="user", object_id=user.pk, data={"method": method},
                     ip=client_ip(request))
        left = user.recovery_codes.filter(used_at__isnull=True).count()
        return Response({"full_session": has_full_session(request), "recovery_codes_left": left})


class MFAStepUpView(APIView):
    """Повторное подтверждение кодом TOTP перед чувствительной командой (резервный код не принимается)."""

    permission_classes = [FullSession]

    def post(self, request):
        code = _valid(s.CodeSerializer, request)["code"]
        try:
            mfa.verify_totp(request.user, code)
        except DomainError as exc:
            _mfa_failure(request, exc)
            raise
        request.session[MFA_AT_SESSION_KEY] = time.time()
        audit.record("auth.mfa_step_up", object_type="user", object_id=request.user.pk, ip=client_ip(request))
        return Response({"mfa_fresh": True, "valid_seconds": settings.MFA_FRESH_SECONDS})


class RecoveryCodesRegenerateView(APIView):
    permission_classes = [RequiresFreshMFA]

    def post(self, request):
        codes = mfa.generate_recovery_codes(request.user)
        audit.record("auth.recovery_codes_regenerated", object_type="user", object_id=request.user.pk,
                     ip=client_ip(request))
        return Response({"recovery_codes": codes})


class SessionListView(APIView):
    permission_classes = [FullSession]

    def get(self, request):
        current = sessions.current(request)
        rows = UserSession.objects.filter(user=request.user, ended_at__isnull=True).order_by("-last_seen_at")
        data = s.SessionSerializer(rows, many=True).data
        for item in data:
            item["current"] = bool(current and str(current.pk) == str(item["id"]))
        return Response({"results": data})


class SessionTerminateView(APIView):
    permission_classes = [FullSession]

    def post(self, request, session_id):
        row = get_object_or_404(UserSession, pk=session_id, user=request.user, ended_at__isnull=True)
        sessions.end(row, "terminated_by_user")
        audit.record("auth.session_terminated", object_type="session", object_id=row.pk, ip=client_ip(request))
        return Response(status=204)


# --- Управление пользователями (только генеральный директор) -----------------------------------


def _company_user(request, user_id) -> User:
    """Пользователь своей компании; чужой или несуществующий — одинаковый 404 и событие безопасности."""
    target = User.objects.filter(pk=user_id, company_id=request.user.company_id).select_related("totp").first()
    if target is None:
        audit.security_event(request, "security.foreign_object", object_type="user", object_id=user_id)
        raise DomainError("not_found", "Не найдено", status=404)
    return target


class UserListView(APIView):
    def get_permissions(self):
        return [IsCEO()] if self.request.method == "GET" else [IsCEO(), RequiresFreshMFA()]

    def get(self, request):
        rows = User.objects.filter(company_id=request.user.company_id).select_related("totp").order_by("email")
        return Response({"results": s.UserSerializer(rows, many=True).data})

    def post(self, request):
        user = users.create_user(request.user, **_valid(s.UserCreateSerializer, request))
        return Response(s.UserSerializer(user).data, status=201)


class UserDetailView(APIView):
    permission_classes = [IsCEO]

    def get(self, request, user_id):
        return Response(s.UserSerializer(_company_user(request, user_id)).data)


class UserLoginAttemptsView(APIView):
    """История входов одного пользователя своей компании (последние записи). Только CEO."""

    permission_classes = [IsCEO]

    def get(self, request, user_id):
        target = _company_user(request, user_id)
        rows = LoginAttempt.objects.filter(user=target).order_by("-created_at")[:200]
        return Response({"results": s.LoginAttemptSerializer(rows, many=True).data})


class UserActionView(APIView):
    """POST /users/{id}/{action}: block, unblock, change-role, reset-2fa, set-password, terminate-sessions."""

    permission_classes = [IsCEO, RequiresFreshMFA]

    def post(self, request, user_id, action):
        target, actor = _company_user(request, user_id), request.user
        if action == "block":
            users.set_active(actor, target, False)
        elif action == "unblock":
            users.set_active(actor, target, True)
        elif action == "change-role":
            users.change_role(actor, target, _valid(s.RoleSerializer, request)["role"])
        elif action == "reset-2fa":
            users.reset_mfa(actor, target)
        elif action == "set-password":
            users.set_password(actor, target, _valid(s.PasswordSerializer, request)["password"])
        elif action == "terminate-sessions":
            users.terminate_sessions(actor, target)
        else:
            raise DomainError("not_found", "Не найдено", status=404)
        target.refresh_from_db()
        return Response(s.UserSerializer(target).data)


class LoginAttemptListView(APIView):
    """Журнал входов своей компании (последние записи)."""

    permission_classes = [IsCEO]

    def get(self, request):
        rows = LoginAttempt.objects.filter(user__company_id=request.user.company_id).order_by("-created_at")[:200]
        return Response({"results": s.LoginAttemptSerializer(rows, many=True).data})

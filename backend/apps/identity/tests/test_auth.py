import pytest
from django.db import IntegrityError, transaction
from django.test import override_settings
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from apps.audit.models import AuditEvent
from apps.identity.models import Role, User
from apps.identity.permissions import DenyByDefault, HasRole, IsCEO
from conftest import TEST_PASSWORD, as_owner, make_user

pytestmark = pytest.mark.django_db


def test_password_is_hashed_with_argon2(ceo):
    assert ceo.password.startswith("argon2")
    assert ceo.check_password(TEST_PASSWORD)


def test_unknown_role_rejected(company):
    with pytest.raises(ValueError):
        User.objects.create_user("x@example.test", TEST_PASSWORD, company=company, role="ADMIN")


def test_only_one_active_ceo_per_company(company, ceo):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_user(company, Role.CEO, email="second-ceo@example.test")


def test_login_with_password_does_not_give_full_session(anon_client, ceo):
    resp = anon_client.post("/api/v1/auth/login", {"email": ceo.email, "password": TEST_PASSWORD})
    assert resp.status_code == 200 and resp.data["mfa_required"] is True
    me = anon_client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.data["full_session"] is False
    assert AuditEvent.objects.filter(action="auth.password_ok", actor_id=ceo.pk).exists()


def test_login_wrong_password_is_uniform_and_audited(anon_client, ceo):
    bad = anon_client.post("/api/v1/auth/login", {"email": ceo.email, "password": "wrong-password-000"})
    missing = anon_client.post("/api/v1/auth/login", {"email": "nobody@example.test", "password": "wrong-password-000"})
    assert bad.status_code == missing.status_code == 401
    assert bad.data == missing.data
    assert bad.data["error"]["code"] == "invalid_credentials"
    with as_owner():  # системная цепочка (без компании) видна только обслуживанию
        assert AuditEvent.objects.filter(action="auth.login_failed", company__isnull=True).count() == 2


def test_inactive_user_cannot_login(anon_client, users):
    user = users[Role.CASHIER]
    user.is_active = False
    user.save()
    resp = anon_client.post("/api/v1/auth/login", {"email": user.email, "password": TEST_PASSWORD})
    assert resp.status_code == 401


def test_me_requires_authentication(anon_client):
    assert anon_client.get("/api/v1/auth/me").status_code == 403


def test_full_session_fixture_and_logout(api_client_for):
    client = api_client_for(Role.ACCOUNTANT)
    me = client.get("/api/v1/auth/me")
    assert me.data["full_session"] is True and me.data["user"]["role"] == "ACCOUNTANT"
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 403


def test_mfa_cannot_be_disabled_outside_debug():
    import importlib

    import config.settings as real

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DJANGO_DEBUG", "0")
        mp.setenv("MFA_REQUIRED", "0")
        mp.setenv("DJANGO_SECRET_KEY", "x")
        mp.setenv("DB_PASSWORD", "x")
        with pytest.raises(Exception, match="MFA_REQUIRED"):
            importlib.reload(real)
    importlib.reload(real)


class _Undeclared(APIView):
    def get(self, request):
        return Response({"ok": True})


class _CeoOnly(APIView):
    permission_classes = [IsCEO]

    def get(self, request):
        return Response({"ok": True})


class _CashierOrAccountant(_CeoOnly):
    permission_classes = [HasRole(Role.CASHIER, Role.ACCOUNTANT)]


def _call(view, user, mfa_ok=True):
    request = APIRequestFactory().get("/x")
    request.session = {"mfa_ok": mfa_ok}
    force_authenticate(request, user=user)
    return view.as_view()(request).status_code


def test_view_without_declared_permissions_is_denied_even_for_ceo(ceo):
    assert _Undeclared.permission_classes == [DenyByDefault]
    assert _call(_Undeclared, ceo) == 403


def test_role_permissions(users):
    assert _call(_CeoOnly, users[Role.CEO]) == 200
    for role in (Role.CASHIER, Role.ACCOUNTANT, Role.CHIEF_ENGINEER, Role.REQUESTER):
        assert _call(_CeoOnly, users[role]) == 404  # закрытый для роли ресурс «не существует»
    assert _call(_CashierOrAccountant, users[Role.CASHIER]) == 200
    assert _call(_CashierOrAccountant, users[Role.CEO]) == 404


def test_role_permission_requires_second_factor(ceo):
    assert _call(_CeoOnly, ceo, mfa_ok=False) == 403
    with override_settings(MFA_REQUIRED=False):
        assert _call(_CeoOnly, ceo, mfa_ok=False) == 200


def test_has_role_rejects_unknown_role():
    with pytest.raises(ValueError):
        HasRole("ADMIN")


def test_request_runs_in_company_context_and_error_rolls_back(api_client_for, company, monkeypatch):
    """Запрос с сессией выполняется под ролью приложения в контексте компании; ошибка откатывает запись."""
    from django.db import connection

    from apps.core.api_errors import DomainError
    from apps.core.models import Sequence
    from apps.identity.api import views

    seen = {}

    def fake_get(self, request):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT current_user, current_setting('app.company_id', true), current_setting('app.role', true)"
            )
            seen["db"] = cur.fetchone()
        Sequence(key="probe").save()
        if request.query_params.get("fail"):
            raise DomainError("probe_failed", "проверка отката", status=409)
        return Response({"ok": True})

    monkeypatch.setattr(views.MeView, "get", fake_get)
    client = api_client_for(Role.CASHIER)
    failed = client.get("/api/v1/auth/me?fail=1")
    assert failed.status_code == 409 and failed.data["error"]["code"] == "probe_failed"
    assert seen["db"] == ("fin_app", str(company.pk), "CASHIER")
    assert Sequence.unscoped.filter(key="probe").count() == 0
    assert client.get("/api/v1/auth/me").status_code == 200
    assert Sequence.unscoped.filter(key="probe", company=company).count() == 1

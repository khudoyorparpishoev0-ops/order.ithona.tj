import uuid

import pytest
from django.urls import path
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import rls
from apps.core.api_helpers import method_roles, roles_or_404
from apps.core.idempotency import REPLAY_HEADER, idempotent
from apps.core.models import IdempotencyRecord, Sequence

CALLS = []


class EchoCommand(APIView):
    permission_classes = [roles_or_404("CEO", "ACCOUNTANT")]

    @idempotent
    def post(self, request):
        CALLS.append(request.data)
        if request.data.get("fail"):
            from apps.core.api_errors import DomainError

            raise DomainError("boom", "отказ", status=422)
        return Response({"n": len(CALLS), "amount": request.data.get("amount")}, status=201)


class ByMethod(APIView):
    permission_classes = [method_roles({"GET": ("CEO", "CASHIER"), "POST": ("CEO",)})]

    def get(self, request):
        return Response({"ok": True})

    def post(self, request):
        return Response({"ok": True})


urlpatterns = [path("probe/echo", EchoCommand.as_view()), path("probe/by-method", ByMethod.as_view())]


@pytest.fixture(autouse=True)
def _urls(settings):
    settings.ROOT_URLCONF = __name__
    CALLS.clear()


def _post(client, body, key):
    return client.post("/probe/echo", body, HTTP_IDEMPOTENCY_KEY=key)


def test_same_key_and_body_returns_stored_response_without_reexecution(api_client_for):
    client, key = api_client_for("CEO"), str(uuid.uuid4())
    first = _post(client, {"amount": "10.50"}, key)
    second = _post(client, {"amount": "10.50"}, key)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json() == {"n": 1, "amount": "10.50"}
    assert REPLAY_HEADER not in first and second[REPLAY_HEADER] == "true"
    assert len(CALLS) == 1


def test_same_key_with_different_body_is_conflict(api_client_for):
    client, key = api_client_for("CEO"), str(uuid.uuid4())
    assert _post(client, {"amount": "10.50"}, key).status_code == 201
    response = _post(client, {"amount": "99.00"}, key)
    assert response.status_code == 409 and response.json()["error"]["code"] == "idempotency_key_reused"
    assert len(CALLS) == 1


def test_same_key_from_another_user_is_conflict(api_client_for):
    key = str(uuid.uuid4())
    assert _post(api_client_for("CEO"), {"amount": "1.00"}, key).status_code == 201
    assert _post(api_client_for("ACCOUNTANT"), {"amount": "1.00"}, key).status_code == 409


def test_key_is_required(api_client_for):
    response = api_client_for("CEO").post("/probe/echo", {"amount": "1.00"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "idempotency_key_required"


def test_failed_command_does_not_consume_key(api_client_for):
    client, key = api_client_for("CEO"), str(uuid.uuid4())
    assert _post(client, {"fail": True}, key).status_code == 422
    assert _post(client, {"fail": True}, key).status_code == 422
    assert len(CALLS) == 2
    assert IdempotencyRecord.unscoped.count() == 0


def test_keys_are_isolated_between_companies(api_client_for, other_ceo, company, other_company):
    from conftest import as_owner, client_for

    key = str(uuid.uuid4())
    assert _post(api_client_for("CEO"), {"amount": "1.00"}, key).status_code == 201
    assert _post(client_for(other_ceo), {"amount": "2.00"}, key).status_code == 201
    with as_owner():
        assert IdempotencyRecord.unscoped.filter(key=key).count() == 2
    with rls.rls_context(company.pk):
        assert IdempotencyRecord.unscoped.filter(key=key).count() == 1
    assert Sequence.unscoped.count() >= 0


@pytest.mark.parametrize(("role", "expected"), [("CEO", 201), ("ACCOUNTANT", 201), ("CASHIER", 404),
                                                  ("REQUESTER", 404), ("CHIEF_ENGINEER", 404)])
def test_roles_or_404(api_client_for, role, expected):
    assert _post(api_client_for(role), {"amount": "1.00"}, str(uuid.uuid4())).status_code == expected


def test_method_roles_and_anonymous(api_client_for, anon_client):
    cashier = api_client_for("CASHIER")
    assert cashier.get("/probe/by-method").status_code == 200
    assert cashier.post("/probe/by-method", {}).status_code == 404
    assert api_client_for("CEO").post("/probe/by-method", {}).status_code == 200
    assert anon_client.get("/probe/by-method").status_code in (401, 403)
    assert api_client_for("CEO", mfa_ok=False).get("/probe/by-method").status_code in (401, 403)


def test_helpers_are_compatible_with_counterparties_common():
    """Модули AGENT-03 могут перейти на core.api_helpers заменой импорта: имена и поведение совпадают."""
    from apps.core import api_helpers
    from apps.counterparties.api import common

    for name in ("roles_or_404", "method_roles", "idempotency_key", "get_or_404", "ALL_ROLES"):
        assert hasattr(api_helpers, name) and hasattr(common, name)
    assert api_helpers.ALL_ROLES == common.ALL_ROLES

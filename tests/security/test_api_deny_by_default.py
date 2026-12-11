"""Запрет по умолчанию: любой маршрут /api/v1 без аутентификации закрыт, кроме явного списка."""

import pytest
from rest_framework.permissions import AllowAny
from rest_framework.test import APIClient

from .rbac_matrix import MATRIX, PUBLIC
from .urlwalk import HTTP_METHODS, api_routes

PUBLIC_ROUTES = {(name, method) for (name, method), e in MATRIX.items() if e["access"] == PUBLIC}


def test_routes_are_discovered():
    names = {r.name for r in api_routes()}
    assert {"auth-login", "auth-me"} <= names


@pytest.mark.django_db
def test_anonymous_is_rejected_everywhere_except_public_list():
    client, leaks = APIClient(), []
    for route in api_routes():
        for m in HTTP_METHODS:
            if (route.name, m.upper()) in PUBLIC_ROUTES:
                continue
            resp = getattr(client, m)(route.path, {}, format="json")
            if resp.status_code not in (401, 403, 404, 405):
                leaks.append(f"{m.upper()} {route.path} -> {resp.status_code}")
    assert not leaks, "маршруты, доступные без аутентификации:\n" + "\n".join(leaks)


def test_allow_any_only_on_public_routes():
    public_names = {name for name, _ in PUBLIC_ROUTES}
    bad = []
    for route in api_routes():
        perms = getattr(route.view_class, "permission_classes", None) or []
        if any(p is AllowAny for p in perms) and route.name not in public_names:
            bad.append(route.name)
        if route.view_class is not None and not perms:
            bad.append(f"{route.name}: пустой permission_classes")
    assert not bad, f"AllowAny или пустые права вне списка публичных: {bad}"


def test_public_list_is_minimal():
    assert PUBLIC_ROUTES == {("auth-csrf", "GET"), ("auth-login", "POST")}, (
        "расширение списка публичных маршрутов требует решения ORCHESTRATOR и правки этого теста"
    )


@pytest.mark.django_db
def test_error_for_anonymous_has_no_internal_details():
    r = APIClient().get("/api/v1/auth/me")
    text = r.content.decode().lower()
    for word in ("traceback", "select ", "psycopg", "/home/"):
        assert word not in text

"""Матричный RBAC-тест и страж полноты матрицы."""

import pytest

from .rbac_matrix import ALLOW, DENY, MATRIX, PUBLIC, ROLES, access_for
from .urlwalk import api_routes
from .world import build_world, call, path_for


def _routes_by_key():
    return {(r.name, m.upper()): r for r in api_routes() for m in r.methods}


def test_every_route_method_is_in_matrix():
    missing = sorted(k for k in _routes_by_key() if k not in MATRIX)
    assert not missing, "маршруты без строки в tests/security/rbac_matrix.py (добавьте по docs/RBAC_MATRIX.md): " + str(
        missing
    )


def test_matrix_has_no_stale_rows():
    stale = sorted(k for k in MATRIX if k not in _routes_by_key())
    assert not stale, f"строки матрицы для несуществующих маршрутов: {stale}"


def test_matrix_uses_only_known_roles_and_values():
    for key, entry in MATRIX.items():
        acc = entry["access"]
        if isinstance(acc, dict):
            assert set(acc) <= set(ROLES), key
            assert set(acc.values()) <= {ALLOW, DENY}, key
        else:
            assert acc in (PUBLIC, ALLOW, DENY), key


CASES = [
    (k, role)
    for k in sorted(MATRIX)
    for role in ROLES
    if MATRIX[k]["access"] != PUBLIC and not MATRIX[k].get("skip_call")
]


@pytest.mark.django_db
@pytest.mark.parametrize("key,role", CASES, ids=[f"{k[1]} {k[0]} as {r}" for k, r in CASES])
def test_role_access(key, role, api_client_for, users, company):
    entry, route = MATRIX[key], _routes_by_key()[key]
    world = build_world(company, users["CEO"]) if "obj" in entry else None
    resp = call(api_client_for(role), key[1], path_for(route, entry, world), entry.get("body"))
    if access_for(entry, role) == ALLOW:
        ok = entry.get("ok")
        assert (resp.status_code in ok) if ok else (resp.status_code < 400), (
            f"{role}: {resp.status_code} {resp.content[:300]}"
        )
    else:
        # Канон: закрытый ресурс для роли не существует — 404; 403 фиксируется как расхождение отдельно.
        assert resp.status_code in (403, 404), f"{role}: ожидался отказ, получен {resp.status_code}"
        if route.pattern.startswith("api/v1/") and not key[0].startswith("auth-"):
            assert resp.status_code == 404, f"{role}: отказ должен быть 404 (канон §1), получен {resp.status_code}"


@pytest.mark.django_db
@pytest.mark.parametrize("key", [k for k, _ in CASES][:: len(ROLES)] or [None])
def test_password_only_session_gets_nothing_beyond_auth(key, api_client_for):
    """Сессия без второго фактора: всё, кроме /auth/*, закрыто."""
    if key is None or key[0].startswith("auth-"):
        pytest.skip("маршруты /auth/* доступны до второго фактора по замыслу")
    route = _routes_by_key()[key]
    resp = getattr(api_client_for("CEO", mfa_ok=False), key[1].lower())(route.path, {}, format="json")
    assert resp.status_code in (401, 403, 404)

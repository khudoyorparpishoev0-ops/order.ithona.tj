"""Матричный RBAC-тест и страж полноты матрицы."""

import pytest

from .flow_world import FlowWorld
from .rbac_matrix import ALLOW, DENY, MATRIX, PUBLIC, ROLES, access_for
from .urlwalk import api_routes
from .world import build_treasury_world, build_world, call, path_for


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


def _world_for(entry, company, users, api_client_for=None):
    kind = entry.get("world") or ("default" if "obj" in entry else None)
    if kind == "flow":
        return FlowWorld(company, users, api_client_for)
    if kind == "treasury":
        return build_treasury_world(company, users)
    if kind == "users":
        return {f"user_{r.lower()}": u for r, u in users.items()}
    if kind == "default":
        return build_world(company, users["CEO"])
    return None


def _violation(entry, route, key, role, resp):
    """Возвращает текст нарушения матрицы или None."""
    status = resp.status_code
    if role in entry.get("expect", {}):
        want = entry["expect"][role]
        return None if status in want else f"{role}: ожидался код из {want}, получен {status}"
    if access_for(entry, role) == ALLOW:
        ok = entry.get("ok")
        good = (status in ok) if ok else (status < 400)
        return None if good else f"{role}: {status} {resp.content[:300]}"
    # Канон: закрытый ресурс для роли не существует — 404.
    if status not in (403, 404) and role not in entry.get("empty", ()):
        return f"{role}: ожидался отказ, получен {status}"
    if route.pattern.startswith("api/v1/") and not key[0].startswith("auth-") and status != 404:
        return f"{role}: отказ должен быть 404 (канон §1), получен {status}"
    return None


@pytest.mark.django_db
@pytest.mark.parametrize("key,role", CASES, ids=[f"{k[1]} {k[0]} as {r}" for k, r in CASES])
def test_role_access(key, role, api_client_for, users, company):
    entry, route = MATRIX[key], _routes_by_key()[key]
    world = _world_for(entry, company, users, api_client_for)
    body = entry.get("body")
    if callable(body):
        body = body(world)
    if "body_for" in entry:
        body = entry["body_for"](world, role)
    if "path" in entry:
        path = "/api/v1/" + entry["path"](world)
    else:
        path = path_for(route, entry, world)
    client = api_client_for(role)
    if entry.get("multipart"):
        from acceptance.flow import pdf
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile("doc.pdf", pdf(), content_type="application/pdf")
        resp = client.post(path, {"file": upload}, format="multipart")
    else:
        resp = call(client, key[1], path, body)
    problem = _violation(entry, route, key, role, resp)
    finding = entry.get("deviation", {}).get(role)
    if role in entry.get("empty", ()):
        # Раздел роли закрыт; допустимый сегодня ответ — пустой список (ничего не раскрывает), но не данные.
        is_empty = entry.get("is_empty", lambda data: data.get("results") == [])
        assert resp.status_code == 404 or is_empty(resp.json()), f"{role}: получены данные закрытого раздела"
        finding = entry.get("empty_finding", "D-13")
    if finding:
        if problem is None:
            pytest.fail(f"расхождение {finding} устранено — уберите пометку из tests/security/rbac_matrix.py")
        pytest.xfail(f"AUDIT_FINDINGS {finding}: {problem}")
    assert problem is None, problem


@pytest.mark.django_db
@pytest.mark.parametrize("key", [k for k, _ in CASES][:: len(ROLES)] or [None])
def test_password_only_session_gets_nothing_beyond_auth(key, api_client_for):
    """Сессия без второго фактора: всё, кроме /auth/*, закрыто."""
    if key is None or key[0].startswith("auth-"):
        pytest.skip("маршруты /auth/* доступны до второго фактора по замыслу")
    route = _routes_by_key()[key]
    resp = getattr(api_client_for("CEO", mfa_ok=False), key[1].lower())(route.path, {}, format="json")
    assert resp.status_code in (401, 403, 404)

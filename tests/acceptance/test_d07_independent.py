"""Независимая проверка D-07 (AGENT-05): статусные команды проекта хранят ключ идемпотентности.

Проверяется через API: запоздалый повтор любой статусной команды с тем же ключом возвращает сохранённый ответ,
не меняет состояние и не пишет второе событие аудита; тот же ключ с другим телом — 409; параллельный повтор
одного ключа выполняет команду один раз; повтор не-CEO — 404 без раскрытия.
"""

import threading
import uuid

import pytest

# Как в test_requests_concurrency: serialized_rollback, иначе последующие транзакционные тесты получают
# дубли django_content_type после очистки БД.
pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True, serialized_rollback=True)]
API = "/api/v1"


def _key():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


@pytest.fixture
def ceo(api_client_for):
    return api_client_for("CEO")


def _project(ceo):
    r = ceo.post(f"{API}/projects", {"name": f"D-07 {uuid.uuid4().hex[:6]}"}, format="json", **_key())
    assert r.status_code == 201, r.content[:300]
    return r.json()["id"]


def _status(ceo, pid):
    return ceo.get(f"{API}/projects/{pid}").json()["status"]


def _audit_count(company, action, pid):
    from apps.audit.models import AuditEvent
    from apps.core.rls import rls_context

    with rls_context(company_id=company.pk):
        return AuditEvent.objects.filter(action=action, object_id=str(pid)).count()


@pytest.mark.parametrize("path,body,after_first,undo", [
    ("activate", {}, "ACTIVE", None),
    ("suspend", {"reason": "пауза"}, "SUSPENDED", ("resume", {})),
    ("complete", {}, "COMPLETED", None),
    ("cancel", {"reason": "отмена"}, "CANCELLED", None),
])
def test_late_replay_returns_stored_response_and_changes_nothing(ceo, company, path, body, after_first, undo):
    pid = _project(ceo)
    if path in ("suspend", "complete"):
        assert ceo.post(f"{API}/projects/{pid}/activate", {}, format="json", **_key()).status_code == 200
    k = _key()
    first = ceo.post(f"{API}/projects/{pid}/{path}", body, format="json", **k)
    assert first.status_code == 200 and first.json()["status"] == after_first, first.content[:300]
    if undo:
        assert ceo.post(f"{API}/projects/{pid}/{undo[0]}", undo[1], format="json", **_key()).status_code == 200
    state = _status(ceo, pid)
    events = _audit_count(company, f"project.{path}", pid)
    late = ceo.post(f"{API}/projects/{pid}/{path}", body, format="json", **k)
    assert late.status_code == 200 and late.json() == first.json(), (late.status_code, late.content[:300])
    assert _status(ceo, pid) == state
    assert _audit_count(company, f"project.{path}", pid) == events
    other = dict(body, reason="другая причина") if body else {"reason": "лишнее"}
    reused = ceo.post(f"{API}/projects/{pid}/{path}", other, format="json", **k)
    assert reused.status_code == 409 and reused.json()["error"]["code"] == "idempotency_key_reused"


def test_parallel_same_key_runs_command_once(ceo, company, api_client_for):
    pid = _project(ceo)
    assert ceo.post(f"{API}/projects/{pid}/activate", {}, format="json", **_key()).status_code == 200
    k = _key()
    results = []

    def go():
        from django.db import connections
        try:
            c = api_client_for("CEO")
            results.append(c.post(f"{API}/projects/{pid}/suspend", {"reason": "пауза"}, format="json", **k).status_code)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(200) >= 1 and all(s in (200, 409) for s in results), results
    assert _status(ceo, pid) == "SUSPENDED"
    assert _audit_count(company, "project.suspend", pid) == 1


@pytest.mark.parametrize("role", ["ACCOUNTANT", "CHIEF_ENGINEER", "CASHIER", "REQUESTER"])
def test_replay_of_ceo_key_by_other_role_is_404(ceo, api_client_for, role):
    pid = _project(ceo)
    k = _key()
    assert ceo.post(f"{API}/projects/{pid}/activate", {}, format="json", **k).status_code == 200
    r = api_client_for(role).post(f"{API}/projects/{pid}/activate", {}, format="json", **k)
    assert r.status_code == 404, (role, r.status_code, r.content[:200])

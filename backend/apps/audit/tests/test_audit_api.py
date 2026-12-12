"""API чтения журнала аудита, истории входов, валют и состояния резервных копий: только CEO, остальным 404."""
import hashlib
import json

import pytest

from apps.audit import services as audit
from apps.core.rls import rls_context
from apps.identity.models import LoginAttempt, Role
from conftest import as_owner, make_user

pytestmark = pytest.mark.django_db
NON_CEO = [r for r in Role.values if r != Role.CEO]


def _routes(user_id):
    return ["/api/v1/audit/events", "/api/v1/audit/integrity", f"/api/v1/users/{user_id}/login-attempts",
            "/api/v1/currencies", "/api/v1/backups/status"]


@pytest.mark.parametrize("role", NON_CEO)
def test_routes_do_not_exist_for_other_roles(api_client_for, users, role):
    client = api_client_for(role)
    missing = client.get("/api/v1/no-such-route-at-all")
    for url in _routes(users[Role.CASHIER].pk):
        resp = client.get(url)
        assert resp.status_code == 404, url
        assert resp.json() == client.get(f"/api/v1/users/{users[Role.CEO].pk}").json(), url
    assert missing.status_code == 404


def test_anonymous_gets_no_data(anon_client, users):
    for url in _routes(users[Role.CASHIER].pk):
        assert anon_client.get(url).status_code in (401, 403), url


def test_events_list_filters_and_redacts_secrets(api_client_for, company, users, other_company):
    ceo = users[Role.CEO]
    with rls_context(company.pk, ceo.pk, "CEO"):
        audit.record("demo.created", object_type="thing", object_id="42",
                     data={"amount": "10.00", "password": "p@ss", "nested": {"api_token": "t", "note": "ok"}})
        audit.record("demo.closed", object_type="thing", object_id="43")
    with as_owner():
        audit.record("demo.created", company_id=other_company.pk, data={"foreign": True})
    client = api_client_for("CEO")
    body = client.get("/api/v1/audit/events", {"action": "demo.", "limit": 10}).json()
    assert body["count"] == 2 and [r["action"] for r in body["results"]] == ["demo.closed", "demo.created"]
    created = body["results"][1]
    assert created["data"] == {"amount": "10.00", "password": "***", "nested": {"api_token": "***", "note": "ok"}}
    assert created["actor_id"] == str(ceo.pk) and created["actor_role"] == "CEO"
    assert "hash" not in created and "prev_hash" not in created
    assert "p@ss" not in json.dumps(body) and "foreign" not in json.dumps(body)
    assert client.get("/api/v1/audit/events", {"object_id": "43"}).json()["count"] == 1
    assert client.get("/api/v1/audit/events", {"actor_id": str(users[Role.CASHIER].pk), "action": "demo."}
                      ).json()["count"] == 0
    assert client.get("/api/v1/audit/events", {"date_to": "2000-01-01"}).json()["count"] == 0
    assert client.get("/api/v1/audit/events", {"date_from": "not-a-date"}).status_code == 422
    assert client.get("/api/v1/audit/events", {"limit": 100000}).json()["limit"] == 200


def test_integrity_reports_chain_state(api_client_for, company):
    client = api_client_for("CEO")
    body = client.get("/api/v1/audit/integrity").json()
    assert body["ok"] is True and body["broken_seq"] is None and body["checked"] >= 0


def test_user_login_history_only_own_company(api_client_for, users, other_company, anon_client):
    cashier = users[Role.CASHIER]
    anon_client.post("/api/v1/auth/login", {"email": cashier.email, "password": "wrong-password-000"})
    foreign = make_user(other_company, Role.CASHIER)
    with as_owner():
        LoginAttempt.objects.create(user=foreign, email=foreign.email, stage="PASSWORD", success=False)
    client = api_client_for("CEO")
    rows = client.get(f"/api/v1/users/{cashier.pk}/login-attempts").json()["results"]
    assert len(rows) == 1 and rows[0]["success"] is False and rows[0]["email"] == cashier.email
    assert "wrong-password-000" not in json.dumps(rows)
    assert client.get(f"/api/v1/users/{foreign.pk}/login-attempts").status_code == 404


def test_currencies_for_ceo(api_client_for):
    rows = api_client_for("CEO").get("/api/v1/currencies").json()["results"]
    assert {r["code"] for r in rows} >= {"TJS", "USD"}
    assert [r["code"] for r in rows if r["is_base"]] == ["TJS"]


def _fake_copy(root, name, tamper=False):
    folder = root / name
    folder.mkdir()
    payload = b"encrypted-bytes"
    (folder / "db.pgc.age").write_bytes(payload)
    manifest = {"format": "fin-backup/1", "created_at": "20270105T030000Z", "database": "fin", "documents_count": 3,
                "files": [{"name": "db.pgc.age", "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                           "plain_sha256": "x"}]}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    digest = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
    (folder / "SHA256SUMS").write_text(f"{manifest['files'][0]['sha256']}  db.pgc.age\n{digest}  manifest.json\n")
    if tamper:
        (folder / "db.pgc.age").write_bytes(b"encrypted-bytez")
    return folder


def test_backup_status_reads_manifest_and_detects_tampering(api_client_for, settings, tmp_path):
    client = api_client_for("CEO")
    settings.BACKUP_DIR = ""
    assert client.get("/api/v1/backups/status").json() == {"configured": False, "count": 0, "latest": None}
    settings.BACKUP_DIR = str(tmp_path)
    assert client.get("/api/v1/backups/status").json() == {"configured": True, "count": 0, "latest": None}
    _fake_copy(tmp_path, "fin-backup-20270104T030000Z")
    _fake_copy(tmp_path, "fin-backup-20270105T030000Z")
    body = client.get("/api/v1/backups/status").json()
    latest = body["latest"]
    assert body["count"] == 2 and latest["name"] == "fin-backup-20270105T030000Z"
    assert latest["created_at"].startswith("2027-01-05T03:00:00") and latest["verified"] is None
    assert latest["files"] == [{"name": "db.pgc.age", "size": 15}] and latest["documents_count"] == 3
    assert str(tmp_path) not in json.dumps(body), "пути сервера не раскрываются"
    assert client.get("/api/v1/backups/status", {"verify": "1"}).json()["latest"]["verified"] is True
    _fake_copy(tmp_path, "fin-backup-20270106T030000Z", tamper=True)
    bad = client.get("/api/v1/backups/status", {"verify": "1"}).json()["latest"]
    assert bad["verified"] is False and bad["problems"] == ["sha256_mismatch:db.pgc.age"]

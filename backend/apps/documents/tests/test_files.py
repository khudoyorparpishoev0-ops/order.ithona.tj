import datetime as dt
import socket
import threading
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.core import rls
from apps.core.api_errors import DomainError
from apps.documents import access, scanners, services, sniff, storage
from apps.documents.models import DownloadLink, StoredFile
from conftest import client_for

from .conftest import DOCX, JPG, PDF, PNG, make_xlsx, make_zip

URL = "/api/v1/documents/files"


def _upload(client, content=PDF, name="invoice.pdf", **extra):
    return client.post(URL, {"file": SimpleUploadedFile(name, content), **extra}, format="multipart")


# --- Тип по содержимому, размер ---------------------------------------------------------------

@pytest.mark.parametrize(("content", "name", "mime"), [
    (PDF, "a.pdf", "application/pdf"), (PNG, "a.png", "image/png"), (JPG, "a.JPG", "image/jpeg"),
    (DOCX, "a.docx", sniff.DOCX),
])
def test_allowed_types_are_detected_by_content(api_client_for, content, name, mime):
    response = _upload(api_client_for("ACCOUNTANT"), content, name)
    assert response.status_code == 201, response.content
    assert response.json()["mime"] == mime


def test_real_xlsx_is_accepted(api_client_for):
    response = _upload(api_client_for("ACCOUNTANT"), make_xlsx(), "табель.xlsx")
    assert response.status_code == 201 and response.json()["mime"] == sniff.XLSX


@pytest.mark.parametrize(("content", "name", "code"), [
    (b"MZ\x90\x00" + b"\x00" * 64, "invoice.pdf", "file_type_not_allowed"),      # исполняемый файл под видом PDF
    (b"<html><script>alert(1)</script></html>", "a.png", "file_type_not_allowed"),
    (PDF, "invoice.png", "file_type_mismatch"),                                 # расширение не соответствует
    (PDF, "invoice", "file_type_mismatch"),
    (make_zip({"evil.sh": b"rm -rf /"}), "a.xlsx", "file_type_not_allowed"),    # произвольный архив
    (make_zip({"[Content_Types].xml": b"", "xl/workbook.xml": b"", "xl/vbaProject.bin": b"x"}), "a.xlsx",
     "file_type_not_allowed"),                                                  # макросы
    (b"", "a.pdf", "file_empty"),
])
def test_disallowed_content_is_rejected(api_client_for, content, name, code):
    response = _upload(api_client_for("ACCOUNTANT"), content, name)
    assert response.status_code == 422 and response.json()["error"]["code"] == code
    assert StoredFile.unscoped.count() == 0


def test_size_limit(api_client_for, settings):
    settings.DOCUMENTS_MAX_BYTES = 100
    response = _upload(api_client_for("ACCOUNTANT"), PDF + b"0" * 200)
    assert response.status_code == 413 and response.json()["error"]["code"] == "file_too_large"


def test_file_name_is_sanitized_and_not_used_in_storage_path(api_client_for, settings):
    response = _upload(api_client_for("ACCOUNTANT"), PDF, "../../etc/pass\x00wd.pdf")
    assert response.status_code == 201
    stored = StoredFile.unscoped.get()
    assert stored.original_name == "passwd.pdf"
    assert "passwd" not in stored.storage_key and stored.storage_key.startswith(str(stored.company_id))
    assert storage.LocalStorage(settings.DOCUMENTS_ROOT).exists(stored.storage_key)


# --- Антивирус ---------------------------------------------------------------------------------

def test_null_scanner_fail_closed_rejects_upload(api_client_for, settings):
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = True
    response = _upload(api_client_for("ACCOUNTANT"))
    assert response.status_code == 503 and response.json()["error"]["code"] == "antivirus_unavailable"
    assert StoredFile.unscoped.count() == 0


def _fake_clamd(reply: bytes):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    received = []

    def serve():
        conn, _ = server.accept()
        with conn:
            buf = b""
            while not buf.endswith(b"\x00\x00\x00\x00"):
                part = conn.recv(65536)
                if not part:
                    break
                buf += part
            received.append(buf)
            conn.sendall(reply)
        server.close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], received


def test_clamd_scanner_protocol_clean_and_infected():
    port, received = _fake_clamd(b"stream: OK\0")
    assert scanners.ClamdScanner("127.0.0.1", port).scan(PDF).status == scanners.CLEAN
    assert received[0].startswith(b"zINSTREAM\0") and PDF in received[0]
    port, _ = _fake_clamd(b"stream: Eicar-Signature FOUND\0")
    result = scanners.ClamdScanner("127.0.0.1", port).scan(PDF)
    assert (result.status, result.detail) == (scanners.INFECTED, "Eicar-Signature")


def test_infected_file_is_rejected_and_clean_is_marked(api_client_for, settings):
    settings.DOCUMENTS_SCANNER = "clamd"
    settings.DOCUMENTS_CLAMD_PORT, _ = _fake_clamd(b"stream: Eicar-Signature FOUND\0")
    response = _upload(api_client_for("ACCOUNTANT"))
    assert response.status_code == 422 and response.json()["error"]["code"] == "file_infected"
    settings.DOCUMENTS_CLAMD_PORT, _ = _fake_clamd(b"stream: OK\0")
    assert _upload(api_client_for("ACCOUNTANT")).json()["av_status"] == "CLEAN"


def test_unreachable_clamd_follows_fail_closed_flag(api_client_for, settings):
    settings.DOCUMENTS_SCANNER = "clamd"
    settings.DOCUMENTS_CLAMD_PORT = 1  # никто не слушает
    assert _upload(api_client_for("ACCOUNTANT")).json()["av_status"] == "SKIPPED"
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = True
    assert _upload(api_client_for("ACCOUNTANT")).status_code == 503


# --- Хранилище ---------------------------------------------------------------------------------

def test_local_storage_refuses_overwrite_and_path_traversal(tmp_path):
    store = storage.LocalStorage(tmp_path / "s")
    store.save("c/aa/1", b"one")
    assert store.open("c/aa/1") == b"one"
    with pytest.raises(storage.StorageError):
        store.save("c/aa/1", b"two")
    with pytest.raises(storage.StorageError):
        store.save("../outside", b"x")
    store.delete("c/aa/1")
    assert not store.exists("c/aa/1")


class FakeS3:
    def __init__(self):
        self.objects, self.calls = {}, []

    def put_object(self, Bucket, Key, Body, **kw):  # noqa: N803
        self.calls.append(("put", kw))
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket, Key):  # noqa: N803
        import io

        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket, Key):  # noqa: N803
        return {"k": self.objects[(Bucket, Key)]}

    def delete_object(self, Bucket, Key):  # noqa: N803
        self.objects.pop((Bucket, Key), None)


def test_s3_storage_interface(api_client_for, settings, django_capture_on_commit_callbacks):
    fake = FakeS3()
    settings.DOCUMENTS_STORAGE, settings.DOCUMENTS_S3_BUCKET = "s3", "fin-docs"
    storage.configure_s3(fake)
    try:
        client = api_client_for("ACCOUNTANT")
        file_id = _upload(client).json()["id"]
        assert len(fake.objects) == 1 and fake.calls[0][1] == {"ServerSideEncryption": "AES256"}
        assert client.get(f"{URL}/{file_id}/content").content == PDF
        with django_capture_on_commit_callbacks(execute=True):
            assert client.delete(f"{URL}/{file_id}").status_code == 204
        assert fake.objects == {}
    finally:
        storage.configure_s3(None)


# --- Права: файл наследует доступ объекта-владельца ---------------------------------------------

def test_unattached_file_is_visible_only_to_uploader_and_ceo(api_client_for):
    file_id = _upload(api_client_for("ACCOUNTANT")).json()["id"]
    assert api_client_for("ACCOUNTANT").get(f"{URL}/{file_id}/content").content == PDF
    assert api_client_for("CEO").get(f"{URL}/{file_id}").status_code == 200
    for role in ("CASHIER", "REQUESTER", "CHIEF_ENGINEER"):
        client = api_client_for(role)
        assert client.get(f"{URL}/{file_id}").status_code == 404
        assert client.get(f"{URL}/{file_id}/content").status_code == 404
        assert client.post(f"{URL}/{file_id}/link").status_code == 404
        assert client.delete(f"{URL}/{file_id}").status_code == 404
    assert AuditEvent.objects.filter(action="security.document_access_denied").count() >= 3


def test_owner_registry_controls_access(api_client_for, users):
    owner_id = uuid.uuid4()
    allowed = {users["ACCOUNTANT"].pk, users["REQUESTER"].pk}
    access.register("probe", can_view=lambda user, oid: oid == owner_id and user.pk in allowed,
                    can_attach=lambda user, oid: oid == owner_id and user.pk == users["ACCOUNTANT"].pk)
    file_id = _upload(api_client_for("ACCOUNTANT"), owner_type="probe", owner_id=str(owner_id)).json()["id"]
    assert api_client_for("REQUESTER").get(f"{URL}/{file_id}/content").status_code == 200
    assert api_client_for("CASHIER").get(f"{URL}/{file_id}/content").status_code == 404
    # прикреплять может только тот, кому разрешил владелец; чужой объект и незарегистрированный тип закрыты
    assert _upload(api_client_for("REQUESTER"), owner_type="probe", owner_id=str(owner_id)).status_code == 404
    assert _upload(api_client_for("ACCOUNTANT"), owner_type="probe", owner_id=str(uuid.uuid4())).status_code == 404
    assert _upload(api_client_for("ACCOUNTANT"), owner_type="unknown", owner_id=str(owner_id)).status_code == 404
    listing = api_client_for("REQUESTER").get(URL, {"owner_type": "probe", "owner_id": str(owner_id)}).json()
    assert [f["id"] for f in listing["results"]] == [file_id]
    # D-23: роль, не видящая владельца, — 404 (объекта для неё нет), а не пустой список
    assert api_client_for("CASHIER").get(URL, {"owner_type": "probe", "owner_id": str(owner_id)}).status_code == 404


def test_file_list_of_invisible_owner_is_404_d23(api_client_for, users):
    """D-23 (RBAC_MATRIX: файлы — только если роль видит объект-владелец). Пустой и непустой владелец ведут себя
    одинаково для роли без доступа — по ответу нельзя узнать, существует ли объект и есть ли у него файлы."""
    owner_id, empty_owner = uuid.uuid4(), uuid.uuid4()
    access.register("probe", can_view=lambda user, oid: user.pk == users["ACCOUNTANT"].pk)
    _upload(api_client_for("ACCOUNTANT"), owner_type="probe", owner_id=str(owner_id))
    for oid in (owner_id, empty_owner):
        q = {"owner_type": "probe", "owner_id": str(oid)}
        for role in ("CHIEF_ENGINEER", "REQUESTER", "CASHIER"):
            resp = api_client_for(role).get(URL, q)
            assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_found", (role, oid)
        assert api_client_for("CEO").get(URL, q).status_code == 200
        assert api_client_for("ACCOUNTANT").get(URL, q).status_code == 200
    # владелец виден, файлов нет — пустой список; незарегистрированный тип для не-CEO — 404, для CEO — пусто
    assert api_client_for("ACCOUNTANT").get(URL, {"owner_type": "probe", "owner_id": str(empty_owner)}).json() == {
        "results": []}
    unknown = {"owner_type": "unknown", "owner_id": str(owner_id)}
    assert api_client_for("ACCOUNTANT").get(URL, unknown).status_code == 404
    assert api_client_for("CEO").get(URL, unknown).json() == {"results": []}


def test_confidential_file_only_for_ceo_at_api_and_db_level(api_client_for, company, users):
    assert _upload(api_client_for("ACCOUNTANT"), is_confidential="true").status_code == 404
    file_id = _upload(api_client_for("CEO"), is_confidential="true").json()["id"]
    access.register("probe", can_view=lambda user, oid: True)
    StoredFile.unscoped.filter(pk=file_id).update(owner_type="probe", owner_id=uuid.uuid4())
    assert api_client_for("ACCOUNTANT").get(f"{URL}/{file_id}").status_code == 404
    assert api_client_for("CEO").get(f"{URL}/{file_id}/content").content == PDF
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        assert StoredFile.unscoped.filter(pk=file_id).count() == 0  # политика БД, а не только приложение
    with rls.rls_context(company.pk, users["CEO"].pk, "CEO"):
        assert StoredFile.unscoped.filter(pk=file_id).count() == 1


def test_files_are_isolated_between_companies(api_client_for, other_ceo, company):
    file_id = _upload(api_client_for("CEO")).json()["id"]
    foreign = client_for(other_ceo)
    assert foreign.get(f"{URL}/{file_id}").status_code == 404
    assert foreign.get(f"{URL}/{file_id}/content").status_code == 404
    assert _upload(foreign).json()["duplicates"] == []  # совпадение с файлом чужой компании не раскрывается


def test_anonymous_and_partial_session_have_no_access(api_client_for, anon_client):
    file_id = _upload(api_client_for("CEO")).json()["id"]
    assert anon_client.get(f"{URL}/{file_id}/content").status_code in (401, 403)
    assert api_client_for("CEO", mfa_ok=False).get(f"{URL}/{file_id}/content").status_code in (401, 403)
    assert _upload(anon_client).status_code in (401, 403)


def test_download_headers_and_audit(api_client_for):
    client = api_client_for("ACCOUNTANT")
    file_id = _upload(client, PDF, "счёт №5.pdf").json()["id"]
    response = client.get(f"{URL}/{file_id}/content")
    assert response["Content-Disposition"].startswith("attachment; filename*=UTF-8''")
    assert response["X-Content-Type-Options"] == "nosniff" and response["Cache-Control"] == "no-store"
    assert AuditEvent.objects.filter(action="document.file_downloaded", object_id=file_id).count() == 1


def test_corrupted_storage_object_is_not_served(api_client_for, settings):
    client = api_client_for("ACCOUNTANT")
    file_id = _upload(client).json()["id"]
    stored = StoredFile.unscoped.get(pk=file_id)
    path = storage.LocalStorage(settings.DOCUMENTS_ROOT)._path(stored.storage_key)
    path.chmod(0o600)
    path.write_bytes(b"%PDF-tampered")
    assert client.get(f"{URL}/{file_id}/content").json()["error"]["code"] == "file_integrity_failed"


# --- Дубликаты ---------------------------------------------------------------------------------

def test_duplicate_is_reported_only_when_the_other_file_is_accessible(api_client_for):
    first = _upload(api_client_for("ACCOUNTANT")).json()["id"]
    again = _upload(api_client_for("ACCOUNTANT"), PDF, "copy.pdf").json()
    assert [d["id"] for d in again["duplicates"]] == [first]
    # Кассир первого файла не видит: о совпадении он не узнаёт ничего.
    assert _upload(api_client_for("CASHIER")).json()["duplicates"] == []
    # Директор видит все совпадения.
    assert len(_upload(api_client_for("CEO")).json()["duplicates"]) == 3


def test_duplicate_of_confidential_file_is_shown_only_to_ceo(api_client_for):
    _upload(api_client_for("CEO"), is_confidential="true")
    assert _upload(api_client_for("ACCOUNTANT")).json()["duplicates"] == []
    assert len(_upload(api_client_for("CEO")).json()["duplicates"]) == 2


# --- Одноразовые ссылки -------------------------------------------------------------------------

def test_one_time_link_works_once_for_same_user_only(api_client_for):
    accountant = api_client_for("ACCOUNTANT")
    file_id = _upload(accountant).json()["id"]
    link = accountant.post(f"{URL}/{file_id}/link").json()
    assert link["expires_in"] == 60
    assert api_client_for("CEO").get(link["url"]).status_code == 404          # чужая ссылка, даже для директора
    assert accountant.get(link["url"]).content == PDF
    assert accountant.get(link["url"]).status_code == 404                      # повторно не работает
    assert DownloadLink.unscoped.get().token_hash not in link["url"]           # в БД только хеш


def test_expired_link_and_unknown_token(api_client_for, anon_client):
    accountant = api_client_for("ACCOUNTANT")
    file_id = _upload(accountant).json()["id"]
    link = accountant.post(f"{URL}/{file_id}/link").json()
    DownloadLink.unscoped.update(expires_at=timezone.now() - dt.timedelta(seconds=1))
    assert accountant.get(link["url"]).status_code == 404
    assert accountant.get("/api/v1/documents/download/unknown-token").status_code == 404
    assert anon_client.get(link["url"]).status_code in (401, 403)


def test_link_stops_working_when_access_is_lost(api_client_for, users):
    owner_id, allowed = uuid.uuid4(), {users["ACCOUNTANT"].pk}
    access.register("probe", can_view=lambda user, oid: user.pk in allowed)
    accountant = api_client_for("ACCOUNTANT")
    file_id = _upload(accountant, owner_type="probe", owner_id=str(owner_id)).json()["id"]
    link = accountant.post(f"{URL}/{file_id}/link").json()
    allowed.clear()
    assert accountant.get(link["url"]).status_code == 404


# --- Неудаляемость ------------------------------------------------------------------------------

def test_unlocked_file_can_be_deleted_by_uploader_and_storage_is_cleaned(api_client_for, settings,
                                                                         django_capture_on_commit_callbacks):
    client = api_client_for("ACCOUNTANT")
    file_id = _upload(client).json()["id"]
    key = StoredFile.unscoped.get(pk=file_id).storage_key
    with django_capture_on_commit_callbacks(execute=True):
        assert client.delete(f"{URL}/{file_id}").status_code == 204
    assert not StoredFile.unscoped.filter(pk=file_id).exists()
    assert not storage.LocalStorage(settings.DOCUMENTS_ROOT).exists(key)
    assert AuditEvent.objects.filter(action="document.file_deleted").count() == 1


def test_locked_file_cannot_be_deleted_even_by_ceo_or_db_owner(api_client_for, company, ceo, settings):
    owner_id = uuid.uuid4()
    access.register("probe", can_view=lambda user, oid: True)
    file_id = _upload(api_client_for("ACCOUNTANT"), owner_type="probe", owner_id=str(owner_id)).json()["id"]
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        assert services.lock_files(owner_type="probe", owner_id=owner_id) == 1
    for role in ("ACCOUNTANT", "CEO"):
        response = api_client_for(role).delete(f"{URL}/{file_id}")
        assert response.status_code == 409 and response.json()["error"]["code"] == "document_locked"
    stored = StoredFile.unscoped.get(pk=file_id)
    assert storage.LocalStorage(settings.DOCUMENTS_ROOT).exists(stored.storage_key)
    for sql in ("DELETE FROM documents_stored_file WHERE id = %s",
                "UPDATE documents_stored_file SET is_locked = false WHERE id = %s",
                "UPDATE documents_stored_file SET owner_id = NULL, owner_type = '' WHERE id = %s"):
        with connection.cursor() as cur:  # владелец БД (суперпользователь) — триггер действует и на него
            cur.execute("SAVEPOINT s")
            with pytest.raises(Exception, match="locked_document"):
                cur.execute(sql, [file_id])
            cur.execute("ROLLBACK TO SAVEPOINT s")


def test_file_content_fields_are_immutable(api_client_for):
    file_id = _upload(api_client_for("ACCOUNTANT")).json()["id"]
    with connection.cursor() as cur:
        with pytest.raises(Exception, match="immutable_row"):
            cur.execute("UPDATE documents_stored_file SET sha256 = %s WHERE id = %s", ["0" * 64, file_id])


def test_upload_service_rejects_oversize_directly(company, ceo, settings):
    settings.DOCUMENTS_MAX_BYTES = 10
    with rls.rls_context(company.pk, ceo.pk, "CEO"), pytest.raises(DomainError) as err:
        services.upload(ceo, name="a.pdf", content=PDF)
    assert err.value.code == "file_too_large"

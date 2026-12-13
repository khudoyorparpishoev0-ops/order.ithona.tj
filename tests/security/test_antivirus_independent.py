"""Независимая проверка антивирусной обработки и ограничений загрузки (A1-06; AGENT-05).

Протокол clamd (INSTREAM) воспроизводится настоящим TCP-сервером в потоке теста: проверяется путь
загрузки через API, а не только класс сканера. Настоящий clamd с сигнатурами проверен отдельно в CI
(задание `containers`, строка EICAR). Здесь: заражённый файл → 422 и ничего не сохранено; clamd недоступен
или отвечает мусором → 503 при fail-closed (промышленный режим), файл не сохранён; лимит размера и
сверка формата по содержимому.
"""

import socket
import struct
import threading

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from acceptance.flow import pdf

pytestmark = pytest.mark.django_db
API = "/api/v1"
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


class FakeClamd:
    """Минимальный clamd: INSTREAM, ответ FOUND, если в потоке есть EICAR, иначе OK; mode='garbage' — мусор."""

    def __init__(self, mode="normal"):
        self.mode, self.seen = mode, []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while len(buf) < 10:
                    buf += conn.recv(10 - len(buf))
                assert buf == b"zINSTREAM\0"
                data = b""
                while True:
                    hdr = b""
                    while len(hdr) < 4:
                        hdr += conn.recv(4 - len(hdr))
                    (n,) = struct.unpack("!L", hdr)
                    if n == 0:
                        break
                    chunk = b""
                    while len(chunk) < n:
                        chunk += conn.recv(n - len(chunk))
                    data += chunk
                self.seen.append(data)
                if self.mode == "garbage":
                    conn.sendall(b"WHAT\0")
                elif EICAR in data:
                    conn.sendall(b"stream: Eicar-Test-Signature FOUND\0")
                else:
                    conn.sendall(b"stream: OK\0")

    def close(self):
        self.sock.close()


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def client(api_client_for):
    return api_client_for("ACCOUNTANT")


def _post(client, content, name="doc.pdf", ctype="application/pdf"):
    return client.post(API + "/documents/files", {"file": SimpleUploadedFile(name, content, content_type=ctype)},
                       format="multipart")


def _stored_count(company):
    from apps.core.rls import rls_context
    from apps.documents.models import StoredFile

    with rls_context(company_id=company.pk):
        return StoredFile.objects.count()


def _clamd(settings, port, fail_closed=True):
    settings.DOCUMENTS_SCANNER = "clamd"
    settings.DOCUMENTS_CLAMD_HOST = "127.0.0.1"
    settings.DOCUMENTS_CLAMD_PORT = port
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = fail_closed


def test_clean_file_goes_through_clamd_and_is_stored_clean(settings, client, company):
    srv = FakeClamd()
    try:
        _clamd(settings, srv.port)
        content = pdf("clean-av")
        resp = _post(client, content)
        assert resp.status_code == 201, resp.content[:300]
        assert srv.seen and srv.seen[-1] == content  # сканер получил ровно содержимое файла
        assert resp.json().get("av_status", "CLEAN") == "CLEAN"
    finally:
        srv.close()


def test_infected_file_rejected_422_and_nothing_stored(settings, client, company):
    srv = FakeClamd()
    try:
        _clamd(settings, srv.port)
        before = _stored_count(company)
        resp = _post(client, b"%PDF-1.4\n" + EICAR + b"\n%%EOF")
        assert resp.status_code == 422 and resp.json()["error"]["code"] == "file_infected", resp.content[:300]
        assert _stored_count(company) == before
    finally:
        srv.close()


@pytest.mark.parametrize("fail_closed", [True])
def test_clamd_down_fail_closed_refuses_upload(settings, client, company, fail_closed):
    _clamd(settings, _free_port(), fail_closed=fail_closed)  # на порту никто не слушает
    before = _stored_count(company)
    resp = _post(client, pdf("av-down"))
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "antivirus_unavailable", resp.content[:300]
    assert _stored_count(company) == before


def test_clamd_garbage_reply_is_not_treated_as_clean(settings, client, company):
    srv = FakeClamd(mode="garbage")
    try:
        _clamd(settings, srv.port)
        before = _stored_count(company)
        resp = _post(client, pdf("av-garbage"))
        assert resp.status_code == 503, resp.content[:300]
        assert _stored_count(company) == before
    finally:
        srv.close()


def test_production_default_is_fail_closed():
    """Без DEBUG отказ сканера = отказ в загрузке (настройка по умолчанию), и compose включает clamd."""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "backend/config/settings.py").read_text(encoding="utf-8")
    assert 'DOCUMENTS_SCAN_FAIL_CLOSED = env_bool("DOCUMENTS_SCAN_FAIL_CLOSED", not DEBUG)' in src
    compose = (Path(__file__).resolve().parents[2] / "infra/docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "DOCUMENTS_SCANNER: clamd" in compose and 'DOCUMENTS_SCAN_FAIL_CLOSED: "1"' in compose


def test_size_limit_413_and_nothing_stored(settings, client, company):
    settings.DOCUMENTS_MAX_BYTES = 2048
    before = _stored_count(company)
    resp = _post(client, pdf("big") + b"0" * 4096)
    assert resp.status_code == 413 and resp.json()["error"]["code"] == "file_too_large"
    assert _stored_count(company) == before


@pytest.mark.parametrize("content,name,code", [
    (b"MZ\x90\x00 fake exe", "doc.pdf", "file_type_not_allowed"),
    (b"<html><script>alert(1)</script></html>", "doc.pdf", "file_type_not_allowed"),
    (b"%PDF-1.4\n1 0 obj\n%%EOF", "doc.png", "file_type_mismatch"),
    (b"", "doc.pdf", "file_empty"),
])
def test_format_checked_by_content_not_by_name(client, company, content, name, code):
    before = _stored_count(company)
    resp = _post(client, content, name=name)
    assert resp.status_code in (413, 422) and resp.json()["error"]["code"] == code, resp.content[:300]
    assert _stored_count(company) == before

"""Антивирусная проверка загружаемых файлов.

DOCUMENTS_SCANNER=null  — проверка не выполняется (разработка); файл помечается SKIPPED.
DOCUMENTS_SCANNER=clamd — демон ClamAV по TCP (протокол INSTREAM).
DOCUMENTS_SCAN_FAIL_CLOSED=1 (по умолчанию в production): если сканер не настроен или недоступен,
загрузка отклоняется; при 0 файл принимается с пометкой SKIPPED.
"""
import socket
import struct
from dataclasses import dataclass

from django.conf import settings

from apps.core.api_errors import DomainError

CLEAN, INFECTED, SKIPPED = "CLEAN", "INFECTED", "SKIPPED"


class ScannerUnavailable(Exception):
    pass


@dataclass(frozen=True)
class ScanResult:
    status: str
    detail: str = ""


class NullScanner:
    def scan(self, data: bytes) -> ScanResult:
        return ScanResult(SKIPPED, "scanner disabled")


class ClamdScanner:
    CHUNK = 64 * 1024

    def __init__(self, host: str, port: int, timeout: float = 30.0):
        self.host, self.port, self.timeout = host, port, timeout

    def scan(self, data: bytes) -> ScanResult:
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.sendall(b"zINSTREAM\0")
                for i in range(0, len(data), self.CHUNK):
                    chunk = data[i:i + self.CHUNK]
                    sock.sendall(struct.pack("!L", len(chunk)) + chunk)
                sock.sendall(struct.pack("!L", 0))
                reply = b""
                while not reply.endswith(b"\0"):
                    part = sock.recv(4096)
                    if not part:
                        break
                    reply += part
        except OSError as exc:
            raise ScannerUnavailable(str(exc)) from exc
        text = reply.rstrip(b"\0").decode("utf-8", "replace").strip()
        if text.endswith("OK"):
            return ScanResult(CLEAN)
        if text.endswith("FOUND"):
            return ScanResult(INFECTED, text.removeprefix("stream:").removesuffix("FOUND").strip())
        raise ScannerUnavailable(f"unexpected clamd reply: {text[:100]}")


def get_scanner():
    if settings.DOCUMENTS_SCANNER == "clamd":
        return ClamdScanner(settings.DOCUMENTS_CLAMD_HOST, settings.DOCUMENTS_CLAMD_PORT)
    return NullScanner()


def scan_or_reject(data: bytes, scanner=None) -> str:
    """Возвращает av_status (CLEAN/SKIPPED) или отклоняет загрузку."""
    scanner = scanner or get_scanner()
    try:
        result = scanner.scan(data)
    except ScannerUnavailable:
        result = ScanResult(SKIPPED, "scanner unavailable")
    if result.status == INFECTED:
        raise DomainError("file_infected", "Файл отклонён антивирусной проверкой", status=422)
    if result.status == SKIPPED and settings.DOCUMENTS_SCAN_FAIL_CLOSED:
        raise DomainError("antivirus_unavailable", "Антивирусная проверка недоступна, загрузка отклонена", status=503)
    return result.status

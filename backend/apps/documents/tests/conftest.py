import io
import zipfile

import pytest

from apps.documents import access

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def make_zip(names: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in names.items():
            zf.writestr(name, data)
    return buf.getvalue()


def make_xlsx() -> bytes:
    import openpyxl

    buf = io.BytesIO()
    wb = openpyxl.Workbook()
    wb.active["A1"] = "вымышленные данные"
    wb.save(buf)
    return buf.getvalue()


DOCX = make_zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})


@pytest.fixture(autouse=True)
def _documents_env(settings, tmp_path):
    settings.DOCUMENTS_STORAGE = "local"
    settings.DOCUMENTS_ROOT = str(tmp_path / "documents")
    settings.DOCUMENTS_SCANNER = "null"
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = False
    before = dict(access._registry)
    yield
    # Снимаются только регистрации, сделанные самим тестом; регистрации модулей (payment_request) остаются.
    access._registry.clear()
    access._registry.update(before)

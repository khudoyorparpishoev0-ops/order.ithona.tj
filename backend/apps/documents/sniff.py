"""Определение типа файла по содержимому. Расширению и заголовку Content-Type клиента не доверяем."""
import io
import zipfile

ALLOWED = {
    "application/pdf": {".pdf"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {".xlsx"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
}
XLSX, DOCX = list(ALLOWED)[3], list(ALLOWED)[4]
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_UNPACKED = 300 * 1024 * 1024


def detect(data: bytes) -> str | None:
    """MIME из белого списка или None (тип не разрешён либо файл повреждён)."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"PK\x03\x04"):
        return _office(data)
    return None


def _office(data: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return None
    if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_ZIP_UNPACKED:
        return None  # архивная «бомба»
    names = {i.filename for i in infos}
    if "[Content_Types].xml" not in names:
        return None
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        return None  # макросы запрещены
    if "xl/workbook.xml" in names:
        return XLSX
    if "word/document.xml" in names:
        return DOCX
    return None


def extension_matches(mime: str, name: str) -> bool:
    dot = name.rfind(".")
    return dot != -1 and name[dot:].lower() in ALLOWED[mime]

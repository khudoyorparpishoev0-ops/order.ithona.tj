"""AGENT-05: секреты директора не появляются ни в одном GET-маршруте /api/v1 для не-CEO ролей.

Охват: все маршруты без параметров пути (отчёты, уведомления, аудит, книга, поиск, справочники, счётчики) плюс
экспорт отчётов. Мир: конфиденциальные счета 1005/1010 с операциями, поступление заказчика на 1005, резерв.
"""

import pytest

from .test_confidentiality_treasury import NON_CEO, secrets_of, w  # noqa: F401
from .urlwalk import api_routes

pytestmark = pytest.mark.django_db
SKIP = ("download", "logout", "export")


def _plain_get_paths():
    out = []
    for r in api_routes():
        if "get" in r.methods and "<" not in r.pattern and not any(s in r.pattern for s in SKIP):
            out.append("/" + r.pattern)
    return sorted(set(out))


def _report_codes(api_client_for):
    resp = api_client_for("CEO").get("/api/v1/reports")
    if resp.status_code != 200:
        return []
    body = resp.json()
    rows = body.get("results", body) if isinstance(body, dict) else body
    return [r["code"] for r in rows if isinstance(r, dict) and "code" in r]


@pytest.mark.parametrize("role", NON_CEO)
def test_no_director_secret_in_any_plain_get_route(role, w, api_client_for):  # noqa: F811
    client, leaks = api_client_for(role), []
    paths = _plain_get_paths()
    paths += [f"/api/v1/reports/{c}" for c in _report_codes(api_client_for)]
    paths += ["/api/v1/notifications/unread-count", "/api/v1/search?q=Секрет", "/api/v1/lookup?q=Секрет"]
    secrets = secrets_of(w)
    for path in paths:
        resp = client.get(path)
        text = resp.content.decode(errors="replace")
        for s in secrets:
            if s in text:
                leaks.append((path, resp.status_code, s))
    assert len(paths) > 60, paths
    assert not leaks, f"{role}: утечка секретов директора: {leaks[:20]}"


def _text_of(blob: bytes) -> bytes:
    """XLSX — zip: распаковываем все части; PDF — извлекаем текст, иначе сжатые потоки скрыли бы утечку."""
    import io
    import zipfile

    if blob[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            return b"".join(z.read(n) for n in z.namelist())
    if blob[:4] == b"%PDF":
        from pypdf import PdfReader

        return "".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(blob)).pages).encode()
    return blob


@pytest.mark.parametrize("role", NON_CEO)
def test_report_exports_do_not_leak_director_secrets(role, w, api_client_for):  # noqa: F811
    client, leaks = api_client_for(role), []
    for code in _report_codes(api_client_for):
        for fmt in ("XLSX", "PDF"):
            resp = client.post(f"/api/v1/reports/{code}/exports", {"format": fmt}, format="json")
            if resp.status_code != 200:
                continue
            blob = _text_of(resp.content)
            for s in secrets_of(w):
                if s.encode() in blob:
                    leaks.append((code, fmt, s))
    assert not leaks, f"{role}: утечка в экспорте: {leaks}"

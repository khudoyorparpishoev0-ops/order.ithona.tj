"""Удаление ещё не привязанной загрузки (D-38, вопрос директору №101; AGENT-05).

`RBAC_MATRIX.md` §G: «Файлы: удалить (только не привязанные к проверенному документу) — только CEO»; §3: «Документы:
удалить — никто». Код (`documents.services.delete_file`) разрешает удаление не привязанной загрузки загрузившему
и CEO. По канону §9.7 при расхождении действует более строгая матрица, поэтому отклонение закреплено strict-xfail
до решения директора №101; бизнес-правило проверяющий не меняет.
"""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from acceptance.flow import pdf

pytestmark = pytest.mark.django_db
API = "/api/v1"


def _upload(client):
    f = SimpleUploadedFile("free.pdf", pdf("free-upload"), content_type="application/pdf")
    r = client.post(API + "/documents/files", {"file": f}, format="multipart")
    assert r.status_code == 201, r.content[:300]
    return r.json()["id"]


def test_ceo_can_delete_own_unattached_upload(api_client_for):
    ceo = api_client_for("CEO")
    fid = _upload(ceo)
    assert ceo.delete(f"{API}/documents/files/{fid}").status_code == 204
    assert ceo.get(f"{API}/documents/files/{fid}").status_code == 404


@pytest.mark.parametrize("role", ["ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_other_user_cannot_delete_someone_elses_upload(api_client_for, role):
    owner = api_client_for("ACCOUNTANT" if role != "ACCOUNTANT" else "REQUESTER")
    fid = _upload(owner)
    assert api_client_for(role).delete(f"{API}/documents/files/{fid}").status_code == 404


@pytest.mark.xfail(strict=True, reason=(
    "D-38 / вопрос №101: матрица — удалить не привязанную загрузку может только CEO; код разрешает загрузившему. "
    "До решения директора действует строгая матрица (канон §9.7)."))
@pytest.mark.parametrize("role", ["ACCOUNTANT", "REQUESTER"])
def test_uploader_without_ceo_role_cannot_delete_unattached_upload(api_client_for, role):
    client = api_client_for(role)
    fid = _upload(client)
    assert client.delete(f"{API}/documents/files/{fid}").status_code in (403, 404)

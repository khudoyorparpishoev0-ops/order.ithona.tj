"""Независимая проверка D-34 (AGENT-05): управляемые часы тестов (`backend/conftest.py`, BUSINESS_CLOCK).

Проверяется: (1) продукт через API видит те же часы, что и тест, в том числе на полуночи Душанбе и смене года;
(2) сроки, считаемые продуктом по `timezone.now()`, реагируют на управляемые часы (ссылка на файл, простой
сессии); (3) где продукт берёт время не из `timezone.now()`, сдвиг часов это не маскирует: 2FA (TOTP и свежесть)
считается по `time.time()`, касание сессии — функцией БД `now()`. Последнее — отдельная находка D-40.
"""

import datetime as dt
import time
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from acceptance.flow import pdf

pytestmark = pytest.mark.django_db
API = "/api/v1"
UTC = dt.UTC


def _key():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


def test_project_code_year_follows_dushanbe_new_year_through_api(business_clock, api_client_for):
    """Код проекта PRJ-<год>: год берётся продуктом из бизнес-даты. 31.12 23:59:59 и 01.01 00:00:01 по Душанбе."""
    business_clock.set(dt.datetime(2026, 12, 31, 18, 59, 59, tzinfo=UTC))
    ceo = api_client_for("CEO")  # вход на тех же часах: иначе сессия «простаивает» с начала прогона (это верно)
    a = ceo.post(f"{API}/projects", {"name": "D-34 до полуночи"}, format="json", **_key())
    business_clock.set(dt.datetime(2026, 12, 31, 19, 0, 1, tzinfo=UTC))
    b = ceo.post(f"{API}/projects", {"name": "D-34 после полуночи"}, format="json", **_key())
    assert a.status_code == 201 and b.status_code == 201, (a.content[:200], b.content[:200])
    codes = (a.json()["code"], b.json()["code"])
    assert codes[0].startswith("PRJ-2026-") and codes[1].startswith("PRJ-2027-"), codes


def test_download_link_ttl_is_enforced_on_controlled_clock(business_clock, api_client_for, settings):
    """Срок одноразовой ссылки продукт сравнивает с timezone.now(): после TTL ссылка не работает."""
    client = api_client_for("ACCOUNTANT")
    f = SimpleUploadedFile("d.pdf", pdf("ttl"), content_type="application/pdf")
    up = client.post(API + "/documents/files", {"file": f}, format="multipart")
    assert up.status_code == 201
    business_clock.set(business_clock.now())
    link = client.post(f"{API}/documents/files/{up.json()['id']}/link", {}, format="json")
    assert link.status_code in (200, 201), link.content[:200]
    business_clock.advance(dt.timedelta(seconds=settings.DOCUMENTS_LINK_TTL_SECONDS + 1))
    assert client.get(link.json()["url"]).status_code in (404, 410)


def test_session_idle_timeout_fires_on_controlled_clock_without_db_touch(business_clock, users, monkeypatch):
    """Простой сессии: созданная и проверенная по часам приложения сессия завершается после SESSION_IDLE_TIMEOUT."""
    from apps.identity import sessions
    from apps.identity.models import UserSession

    business_clock.set(business_clock.now())
    row = UserSession.objects.create(user=users["CEO"], key_hash=uuid.uuid4().hex, last_seen_at=business_clock.now())

    class _Req:
        pass

    req = _Req()
    from django.conf import settings
    business_clock.advance(dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT + 1))
    monkeypatch.setattr(sessions, "current", lambda r: UserSession.objects.get(pk=row.pk))  # без cookie
    assert sessions.validate(req) is False
    assert UserSession.objects.get(pk=row.pk).end_reason == "idle_timeout"


def test_totp_and_mfa_freshness_use_real_time_not_shifted_clock(business_clock):
    """2FA считает время по time.time(): перевод управляемых часов не делает код или подтверждение «свежим»
    или «устаревшим» — сдвиг часов тестов не маскирует дефекты 2FA (и тесты 2FA не опираются на него)."""
    from apps.identity import mfa, permissions

    business_clock.set(dt.datetime(2030, 1, 1, tzinfo=UTC))
    assert abs(time.time() - dt.datetime.now(UTC).timestamp()) < 5
    src_mfa = open(mfa.__file__, encoding="utf-8").read()
    src_perm = open(permissions.__file__, encoding="utf-8").read()
    assert "int(time.time()) // STEP" in src_mfa
    assert "time.time() - float(at)" in src_perm


# D-40 исправлен (identity 0007): касание сессии пишет время приложения. Тест проверяет путь продукта.
def test_session_touch_and_idle_check_use_one_clock(users, business_clock, monkeypatch):
    from django.db import connection
    from django.utils import timezone

    from apps.identity.models import UserSession

    row = UserSession.objects.create(user=users["CEO"], key_hash=uuid.uuid4().hex, last_seen_at=timezone.now())
    from apps.identity import sessions

    sessions._mark(row)
    row.refresh_from_db()
    assert row.last_seen_at <= timezone.now() + dt.timedelta(seconds=1), (row.last_seen_at, timezone.now())
    with connection.cursor() as cur:  # двухаргументной функции, пишущей now() БД, больше нет
        cur.execute("SELECT count(*) FROM pg_proc WHERE proname = 'fin_auth_session_mark' AND pronargs = 2")
        assert cur.fetchone()[0] == 0
    # AGENT-05: главное следствие — после касания простой снова наступает по часам приложения.
    from django.conf import settings
    business_clock.set(timezone.now())
    sessions._mark(row)
    business_clock.advance(dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT + 1))
    monkeypatch.setattr(sessions, "current", lambda r: UserSession.objects.get(pk=row.pk))
    assert sessions.validate(object()) is False
    assert UserSession.objects.get(pk=row.pk).end_reason == "idle_timeout"

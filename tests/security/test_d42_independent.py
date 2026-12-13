"""D-42, независимая проверка AGENT-05: отметка сессии не продлевает её произвольным временем.

Дополняет тесты AGENT-01 (apps/identity/tests/test_session_mark_d42.py) сценариями, которых там нет:
завершённая сессия не оживает, выход по HTTP при часах приложения далеко в будущем завершает сессию,
одновременные касание и выход не оставляют сессию живой.
"""
import datetime as dt
import uuid

import pytest
from backend_fixtures import client_for
from django.conf import settings
from django.db import connection

from apps.identity.models import Role, UserSession

pytestmark = pytest.mark.django_db
TOL = dt.timedelta(seconds=settings.SESSION_CLOCK_SKEW_TOLERANCE)


def _db_now():
    with connection.cursor() as cur:
        cur.execute("SELECT now()")
        return cur.fetchone()[0]


def _mark(key_hash, at, reason=""):
    with connection.cursor() as cur:
        cur.execute("SELECT fin_auth_session_mark(%s, %s, %s)", [key_hash, reason, at])


def test_ended_session_is_not_revived_by_mark(users):
    now = _db_now()
    row = UserSession.objects.create(user=users[Role.CASHIER], key_hash=uuid.uuid4().hex, last_seen_at=now)
    _mark(row.key_hash, now, "logout")
    row.refresh_from_db()
    ended = row.ended_at
    _mark(row.key_hash, now + dt.timedelta(days=30))           # касание после завершения
    _mark(row.key_hash, now + dt.timedelta(days=30), "other")  # повторное завершение
    row.refresh_from_db()
    assert (row.ended_at, row.end_reason) == (ended, "logout")
    assert row.last_seen_at <= now + TOL


def test_far_future_mark_on_unknown_hash_changes_nothing(users):
    now = _db_now()
    row = UserSession.objects.create(user=users[Role.CEO], key_hash=uuid.uuid4().hex, last_seen_at=now)
    _mark(uuid.uuid4().hex, now + dt.timedelta(days=365))
    row.refresh_from_db()
    assert row.last_seen_at == now and row.ended_at is None


def test_http_logout_with_app_clock_ahead_records_bounded_end_time(users, business_clock):
    """Часы приложения впереди БД больше допуска (10 мин): выход по HTTP завершает сессию,
    время завершения в БД — не позже now() БД + допуск."""
    user = users[Role.ACCOUNTANT]
    business_clock.set(_db_now())
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    db_now = _db_now()
    business_clock.set(db_now + dt.timedelta(minutes=10))
    assert client.post("/api/v1/auth/logout").status_code == 204
    row = UserSession.objects.get(user=user)
    assert row.end_reason == "logout" and row.ended_at is not None
    assert row.ended_at <= _db_now() + TOL + dt.timedelta(seconds=5), (row.ended_at, db_now)
    business_clock.set(_db_now())
    assert client.get("/api/v1/auth/me").status_code in (401, 403)  # сессия завершена, не продлена


def test_idle_timeout_uses_bounded_time(users, business_clock):
    """Касание с часами впереди не даёт «запаса» простоя больше допуска."""
    user = users[Role.REQUESTER]
    base = _db_now()
    business_clock.set(base)
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    UserSession.objects.filter(user=user).update(last_seen_at=base - dt.timedelta(minutes=5))
    business_clock.set(base + dt.timedelta(hours=6))  # попытка «продлить вперёд» (если бы время приняли)
    client.get("/api/v1/auth/me")
    row = UserSession.objects.get(user=user)
    assert row.last_seen_at <= _db_now() + TOL + dt.timedelta(seconds=5)


@pytest.mark.db_owner("прямая запись роли приложения при установленном контексте компании")
def test_d44_app_role_with_context_cannot_push_last_seen_into_future(users):
    """D-44 (найдено AGENT-05): ограничение D-42 действует только в функции; при контексте компании роль
    приложения пишет identity_user_session напрямую. Ожидаемое поведение — граница now() + допуск и в таблице."""
    u = users[Role.CASHIER]
    now = _db_now()
    row = UserSession.objects.create(user=u, key_hash=uuid.uuid4().hex, last_seen_at=now)
    with connection.cursor() as cur:
        cur.execute("SAVEPOINT d44")
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        cur.execute("SELECT set_config('app.company_id', %s, true), set_config('app.user_id', %s, true), "
                    "set_config('app.role', 'CASHIER', true)", [str(u.company_id), str(u.pk)])
        refused = False
        try:
            cur.execute("UPDATE identity_user_session SET last_seen_at = now() + interval '100 days' WHERE id = %s",
                        [row.pk])
            cur.execute("SELECT last_seen_at FROM identity_user_session WHERE id = %s", [row.pk])
            seen = cur.fetchone()
        except Exception:  # noqa: BLE001 — отказ БД тоже допустимое исправление
            refused, seen = True, None
        cur.execute("ROLLBACK TO SAVEPOINT d44")
    assert refused or seen is None or seen[0] <= now + TOL + dt.timedelta(seconds=5), seen

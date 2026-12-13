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


def _as_app(user, sql, params):
    """Выполняет SQL ролью приложения с контекстом компании; возвращает (ok, rows|ошибка)."""
    with connection.cursor() as cur:
        cur.execute("SAVEPOINT d4x")
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        cur.execute("SELECT set_config('app.company_id', %s, true), set_config('app.user_id', %s, true), "
                    "set_config('app.role', 'CEO', true)", [str(user.company_id), str(user.pk)])
        try:
            cur.execute(sql, params)
            out = (True, cur.fetchall() if cur.description else cur.rowcount)
        except Exception as exc:  # noqa: BLE001 — отказ БД проверяется вызывающим
            out = (False, str(exc))
        cur.execute("ROLLBACK TO SAVEPOINT d4x")
    return out


@pytest.mark.db_owner("вставка ролью приложения при контексте")
def test_d44_insert_with_future_time_is_clamped(users):
    u = users[Role.CEO]
    ok, rows = _as_app(u, "INSERT INTO identity_user_session (id, user_id, key_hash, last_seen_at, created_at, "
                          "end_reason, user_agent) VALUES (gen_random_uuid(), %s, %s, now() + interval '9 days', "
                          "now(), '', '') RETURNING last_seen_at - now()", [u.pk, uuid.uuid4().hex])
    assert ok and rows[0][0] <= TOL + dt.timedelta(seconds=1), rows


@pytest.mark.db_owner("попытки отключить триггер ролью приложения")
def test_d44_app_role_cannot_disable_time_bound_trigger(users):
    u = users[Role.CEO]
    for sql in ("SET LOCAL session_replication_role = replica",
                "ALTER TABLE identity_user_session DISABLE TRIGGER user_session_time_bound"):
        ok, err = _as_app(u, sql, None)
        assert not ok, sql


@pytest.mark.db_owner("оживление завершённой сессии ролью приложения")
def test_d46_app_role_cannot_revive_ended_session(users):
    """D-46 (найдено AGENT-05): завершённую сессию (выход) нельзя вернуть, обнулив ended_at."""
    u = users[Role.CEO]
    row = UserSession.objects.create(user=u, key_hash=uuid.uuid4().hex, last_seen_at=_db_now())
    _mark(row.key_hash, _db_now(), "logout")
    ok, rows = _as_app(u, "UPDATE identity_user_session SET ended_at = NULL, end_reason = '' WHERE id = %s "
                          "RETURNING ended_at", [row.pk])
    assert not ok or rows == [] or rows[0][0] is not None, "завершённая сессия оживлена"


@pytest.mark.db_owner("удаление и повторная вставка сессии ролью приложения")
def test_d46_ended_session_cannot_be_recreated_with_same_key(users):
    """Обход D-46: удалить завершённую строку и вставить открытую с тем же ключом — сессия ожила бы."""
    u = users[Role.CEO]
    row = UserSession.objects.create(user=u, key_hash=uuid.uuid4().hex, last_seen_at=_db_now())
    _mark(row.key_hash, _db_now(), "logout")
    ok, rows = _as_app(
        u, "WITH d AS (DELETE FROM identity_user_session WHERE id = %s RETURNING key_hash) "
           "INSERT INTO identity_user_session "
           "(id, user_id, key_hash, last_seen_at, created_at, end_reason, user_agent) "
           "SELECT gen_random_uuid(), %s, d.key_hash, now(), now(), '', '' FROM d RETURNING ended_at", [row.pk, u.pk])
    assert not ok or rows == [], f"завершённая сессия пересоздана открытой: {rows}"


def _ended(u):
    row = UserSession.objects.create(user=u, key_hash=uuid.uuid4().hex, last_seen_at=_db_now())
    _mark(row.key_hash, _db_now(), "logout")
    return row


@pytest.mark.db_owner("попытки обхода D-48 ролью приложения")
@pytest.mark.parametrize("sql", [
    "TRUNCATE identity_user_session",
    "TRUNCATE identity_ended_session_key",
    "DELETE FROM identity_ended_session_key WHERE key_hash = %(key)s",
    "UPDATE identity_ended_session_key SET key_hash = 'zz' WHERE key_hash = %(key)s",
    "DELETE FROM identity_user_session WHERE id = %(id)s",
])
def test_d48_app_role_cannot_erase_ended_session_or_registry(users, sql):
    u = users[Role.CEO]
    row = _ended(u)
    ok, out = _as_app(u, sql, {"key": row.key_hash, "id": row.pk})
    assert not ok or out == 0, (sql, out)


@pytest.mark.db_owner("смена ключа открытой сессии на ключ завершённой")
def test_d48_open_session_cannot_take_ended_key(users):
    u = users[Role.CEO]
    ended = _ended(u)
    live = UserSession.objects.create(user=u, key_hash=uuid.uuid4().hex, last_seen_at=_db_now())
    # ключ завершённой строки освобождаем (сама строка остаётся завершённой), затем пробуем отдать его живой
    ok, out = _as_app(u, "UPDATE identity_user_session SET key_hash = 'freed-' || id WHERE id = %s; "
                         "UPDATE identity_user_session SET key_hash = %s WHERE id = %s RETURNING ended_at",
                      [ended.pk, ended.key_hash, live.pk])
    assert not ok, f"живая сессия получила ключ завершённой: {out}"


@pytest.mark.db_owner("права на реестр у PUBLIC")
def test_d48_registry_not_writable_by_public():
    with connection.cursor() as cur:
        for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "SELECT"):
            cur.execute("SELECT has_table_privilege('public', 'identity_ended_session_key', %s)", [priv])
            assert cur.fetchone()[0] is False, priv
        cur.execute("SELECT has_table_privilege(%s, 'identity_ended_session_key', 'DELETE') OR "
                    "has_table_privilege(%s, 'identity_ended_session_key', 'UPDATE')",
                    [settings.DB_APP_ROLE, settings.DB_APP_ROLE])
        assert cur.fetchone()[0] is False


@pytest.mark.db_owner("полная цепочка обхода D-48")
def test_d48_full_chain_cannot_revive_ended_session(users):
    """Удалить ключ из реестра, удалить завершённую строку, вставить открытую с тем же ключом."""
    u = users[Role.CEO]
    row = _ended(u)
    ok, rows = _as_app(
        u, "DELETE FROM identity_ended_session_key WHERE key_hash = %s; "  # отдельные команды: новый снимок
           "DELETE FROM identity_user_session WHERE id = %s; "
           "INSERT INTO identity_user_session "
           "(id, user_id, key_hash, last_seen_at, created_at, end_reason, user_agent) "
           "VALUES (gen_random_uuid(), %s, %s, now(), now(), '', '') RETURNING ended_at",
        [row.key_hash, row.pk, u.pk, row.key_hash])
    assert not ok, f"завершённая сессия пересоздана открытой (вставлено строк: {rows})"

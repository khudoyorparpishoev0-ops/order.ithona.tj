"""D-42: отметка активности сессии не принимает произвольное время от роли приложения.

`fin_auth_session_mark(hash, reason, p_at)` выполняется с правами владельца до контекста компании. В БД время
ограничено: не позже now() БД + допуск (`SESSION_CLOCK_SKEW_TOLERANCE`) и не раньше уже записанного
`last_seen_at`. Внутри допуска время — из приложения (единые часы с проверкой простоя, D-40)."""

import datetime as dt
import threading
import uuid

import pytest
from django.conf import settings
from django.db import connection, connections
from django.utils import timezone

from apps.identity import sessions
from apps.identity.models import Role, UserSession
from conftest import client_for

pytestmark = pytest.mark.django_db
TOL = dt.timedelta(seconds=settings.SESSION_CLOCK_SKEW_TOLERANCE)
SIG = "fin_auth_session_mark(text, text, timestamptz)"


def _db_now(conn=connection):
    with conn.cursor() as cur:
        cur.execute("SELECT now()")
        return cur.fetchone()[0]


def _call(row, at, reason="", conn=connection):
    with conn.cursor() as cur:
        cur.execute("SELECT fin_auth_session_mark(%s, %s, %s)", [row.key_hash, reason, at])


def _row(user, last_seen):
    return UserSession.objects.create(user=user, key_hash=uuid.uuid4().hex, last_seen_at=last_seen)


def test_normal_activity_writes_application_time(users):
    now = _db_now()
    row = _row(users[Role.CEO], now - dt.timedelta(minutes=5))
    _call(row, now)
    row.refresh_from_db()
    assert row.last_seen_at == now


def test_skew_within_tolerance_is_kept(users):
    now = _db_now()
    row = _row(users[Role.CEO], now - dt.timedelta(minutes=5))
    ahead = now + TOL - dt.timedelta(seconds=1)
    _call(row, ahead)
    row.refresh_from_db()
    assert row.last_seen_at == ahead  # часы приложения чуть впереди БД — время приложения сохраняется


def test_future_time_beyond_tolerance_is_clamped(users):
    now = _db_now()
    row = _row(users[Role.CEO], now - dt.timedelta(minutes=5))
    _call(row, now + dt.timedelta(days=365))
    row.refresh_from_db()
    assert row.last_seen_at == now + TOL  # не «продлить вперёд» больше чем на допуск


def test_past_time_does_not_move_last_seen_back(users):
    now = _db_now()
    row = _row(users[Role.CEO], now)
    _call(row, now - dt.timedelta(days=3))
    row.refresh_from_db()
    assert row.last_seen_at == now


def test_end_time_cannot_be_in_far_future(users):
    now = _db_now()
    row = _row(users[Role.CEO], now)
    _call(row, now + dt.timedelta(days=30), reason="idle_timeout")
    row.refresh_from_db()
    assert row.ended_at == now + TOL and row.end_reason == "idle_timeout"
    _call(row, now)  # завершённая сессия больше не продлевается
    row.refresh_from_db()
    assert row.last_seen_at == now and row.ended_at == now + TOL


def test_app_clock_ahead_beyond_tolerance_is_clamped_through_request(users, business_clock):
    """Часы приложения впереди БД на 10 минут (больше допуска): касание через запрос пишет не время приложения,
    а now() БД + допуск. Сессия от этого лишь раньше простаивает (безопасный отказ), а не продлевается вперёд."""
    user = users[Role.CASHIER]
    # Сессия создаётся по часам, совпадающим с БД: иначе смещение прогона (D-34, до ~12 ч вечером)
    # плюс прыжок вперёд превышает абсолютный срок жизни сессии, и тест зависит от времени суток.
    business_clock.set(_db_now())
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    db_now = _db_now()
    business_clock.set(db_now + dt.timedelta(minutes=10))  # именно впереди часов БД (часы прогона сдвинуты назад)
    UserSession.objects.filter(user=user).update(last_seen_at=db_now - sessions.TOUCH_INTERVAL)
    assert client.get("/api/v1/auth/me").status_code == 200  # касание
    row = UserSession.objects.get(user=user)
    assert row.last_seen_at <= db_now + TOL + dt.timedelta(seconds=5), (row.last_seen_at, db_now)
    assert row.last_seen_at < timezone.now() - dt.timedelta(minutes=5)  # время приложения не принято
    assert row.last_seen_at >= db_now  # касание состоялось (время сдвинулось вперёд, но не дальше допуска)


def test_idle_timeout_still_ends_session(users, business_clock):
    user = users[Role.ACCOUNTANT]
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    business_clock.advance(dt.timedelta(seconds=settings.SESSION_IDLE_TIMEOUT + 1))
    assert client.get("/api/v1/auth/me").status_code == 403
    assert UserSession.objects.get(user=user).end_reason == "idle_timeout"


def test_second_factor_session_unaffected(users):
    """Полная сессия (пароль + второй фактор) работает; отметка второго фактора пишется не этой функцией."""
    user = users[Role.CEO]
    client = client_for(user)
    assert client.get("/api/v1/auth/me").status_code == 200
    row = UserSession.objects.get(user=user)
    assert row.ended_at is None


@pytest.mark.db_owner("проверка прав по каталогу PostgreSQL")
def test_minimal_database_rights():
    role = settings.DB_APP_ROLE
    with connection.cursor() as cur:
        cur.execute("SELECT has_function_privilege(%s, %s, 'EXECUTE')", [role, SIG])
        assert cur.fetchone()[0] is True
        cur.execute("SELECT prosecdef, proconfig, proacl::text FROM pg_proc WHERE oid = %s::regprocedure", [SIG])
        secdef, config, acl = cur.fetchone()
        assert secdef is True
        assert any(c.startswith("search_path=") for c in config)
        entries = acl.strip("{}").split(",")
        assert not any(e.startswith("=") for e in entries), acl  # PUBLIC не может вызывать функцию
        cur.execute("SELECT count(*) FROM pg_proc WHERE proname = 'fin_auth_session_mark'")
        assert cur.fetchone()[0] == 1  # других вариантов (с временем БД, без ограничения) нет
        cur.execute("SELECT has_table_privilege(%s, 'identity_user_session', 'TRUNCATE')", [role])
        assert cur.fetchone()[0] is False


@pytest.mark.db_owner("прямая запись в таблицу под ролью приложения без контекста компании")
def test_app_role_cannot_write_sessions_directly_without_context(users):
    row = _row(users[Role.CEO], _db_now())
    with connection.cursor() as cur:
        cur.execute("SAVEPOINT d42")
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        cur.execute("SELECT set_config('app.company_id', '', true), set_config('app.user_id', '', true), "
                    "set_config('app.role', '', true)")
        cur.execute("UPDATE identity_user_session SET last_seen_at = now() + interval '100 days' WHERE id = %s",
                    [row.pk])
        assert cur.rowcount == 0  # RLS: без контекста строки не видны — обход функции невозможен
        cur.execute("ROLLBACK TO SAVEPOINT d42")
    row.refresh_from_db()
    assert row.last_seen_at < _db_now() + TOL


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_concurrent_touches_keep_latest_time(users):
    now = timezone.now()
    row = _row(users[Role.CEO], now - dt.timedelta(minutes=10))
    moments = [now - dt.timedelta(seconds=s) for s in (50, 10, 40, 0, 30, 20)]
    errors = []
    barrier = threading.Barrier(len(moments))

    def worker(at):
        try:
            barrier.wait()
            _call(row, at, conn=connections["default"])
        except Exception as exc:  # noqa: BLE001 — собираем для проверки ниже
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(m,)) for m in moments]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    row.refresh_from_db()
    assert row.last_seen_at == max(moments)  # монотонно: ни одно касание не откатило время назад

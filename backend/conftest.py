"""Общие фикстуры. Данные вымышленные; реальные финансовые данные в тестах запрещены."""
import os
from contextlib import contextmanager

import pytest
from rest_framework.test import APIClient

from apps.core.context import company_context
from apps.core.models import Company, CompanySettings
from apps.identity.models import Role, User
from apps.identity.permissions import MFA_AT_SESSION_KEY, MFA_SESSION_KEY

TEST_PASSWORD = "Test-password-12345"

# --- D-34: контролируемое тестовое время ---------------------------------------------------------------
# Бизнес-дата («сегодня» по Asia/Dushanbe) в коде продукта получается только из django.utils.timezone.now()
# (core.timeutils.business_now/business_today, ledger.services.business_today, timezone.now() в сервисах).
# Раньше тесты брали TODAY = business_today() при импорте модуля, а код продукта — в момент вызова; прогон,
# пересекающий полночь по Душанбе (19:00 UTC), давал ложные падения. Теперь у тестов одни часы с продуктом:
# timezone.now подменяется в одной точке на BUSINESS_CLOCK. Часы идут в реальном темпе, но сдвинуты так, что
# прогон стартует в 12:00 по Душанбе (12 часов запаса до полуночи) и сдвиг не положителен: сессии, продлённые
# функцией БД now(), не устаревают из-за сдвига. Сдвиг вычисляет главный процесс и передаёт процессам
# pytest-xdist через окружение — у всех процессов одна дата, сбор тестов одинаков. Тест может заморозить или
# перевести часы фикстурой business_clock (возвращаются после теста).
import datetime as _dt  # noqa: E402

from django.utils import timezone as _tz  # noqa: E402

from apps.core.timeutils import BUSINESS_TZ  # noqa: E402

# Модуль может быть загружен дважды (как conftest и как backend_fixtures в tests/): реальные часы берутся
# один раз и запоминаются в django.utils.timezone, иначе сдвиг применился бы дважды.
_REAL_NOW = getattr(_tz, "_fin_real_now", _tz.now)
_tz._fin_real_now = _REAL_NOW


def _clock_offset() -> _dt.timedelta:
    raw = os.environ.get("TEST_BUSINESS_CLOCK_OFFSET")
    if raw is None:
        local = _REAL_NOW().astimezone(BUSINESS_TZ)
        noon = local.replace(hour=12, minute=0, second=0, microsecond=0)
        if noon > local:
            noon -= _dt.timedelta(days=1)
        raw = str((noon - local).total_seconds())
        os.environ["TEST_BUSINESS_CLOCK_OFFSET"] = raw
    return _dt.timedelta(seconds=float(raw))


class BusinessClock:
    def __init__(self, offset: _dt.timedelta):
        self.offset, self.frozen = offset, None
        self.real_now = _REAL_NOW  # источник реального времени (подменяется в тесте регрессии)

    def now(self) -> _dt.datetime:
        return self.frozen if self.frozen is not None else self.real_now() + self.offset

    def set(self, moment: _dt.datetime) -> None:
        """Замораживает часы на моменте (aware datetime)."""
        assert moment.tzinfo is not None
        self.frozen = moment.astimezone(_dt.UTC)

    def advance(self, delta: _dt.timedelta) -> None:
        self.frozen = self.now() + delta

    def reset(self) -> None:
        self.frozen, self.real_now = None, _REAL_NOW

    def today(self) -> _dt.date:
        return self.now().astimezone(BUSINESS_TZ).date()


BUSINESS_CLOCK = getattr(_tz, "_fin_business_clock", None) or BusinessClock(_clock_offset())
_tz._fin_business_clock = BUSINESS_CLOCK
_tz.now = BUSINESS_CLOCK.now
TEST_TODAY = BUSINESS_CLOCK.today()  # бизнес-дата прогона (одна для всех процессов), см. D-34


@pytest.fixture
def business_clock():
    """Управляемые часы теста: .set(moment), .advance(delta); после теста — снова общие часы прогона."""
    yield BUSINESS_CLOCK
    BUSINESS_CLOCK.reset()

# Режим TEST_AS_APP_ROLE=1: каждый тест с БД выполняется так, как если бы приложение соединилось
# самой ролью fin_app (SET SESSION AUTHORIZATION — пользователь сеанса без SUPERUSER/BYPASSRLS;
# RESET ROLE возвращает к fin_app, а не к владельцу). Подготовку данных, которую в production делает
# владелец схемы или администратор (создание компании и пользователей), фикстуры выполняют в as_owner().
#
# Режим TEST_AS_APP_ROLE=2 (строгий): под fin_app выполняется ВСЁ тело теста — прямые вызовы сервисов,
# ORM и сырой SQL, а не только HTTP-запросы. Под владельцем остаётся только подготовка: фикстуры и то,
# что явно обёрнуто в as_owner(). Python-контекст компании (company_context) в этом режиме зеркалируется
# в контекст БД (app.company_id / app.user_id / app.role), как это делает rls_context в приложении, —
# иначе RLS отклоняла бы любую запись теста, работающего через менеджеры моделей.
_MODE = os.environ.get("TEST_AS_APP_ROLE", "")
AS_APP_ROLE = _MODE in ("1", "2")
STRICT_APP_ROLE = _MODE == "2"


@contextmanager
def as_owner():
    """Временно возвращает права владельца схемы (только подготовка данных теста)."""
    if not AS_APP_ROLE:
        yield
        return
    from django.conf import settings
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT session_user")
        was_app = cur.fetchone()[0] == settings.DB_APP_ROLE
        if was_app:
            cur.execute("RESET SESSION AUTHORIZATION")
    try:
        yield
    finally:
        if was_app and not connection.needs_rollback:
            with connection.cursor() as cur:
                cur.execute(f'SET SESSION AUTHORIZATION "{settings.DB_APP_ROLE}"')


if AS_APP_ROLE:
    # Каждый HTTP-запрос теста целиком (промежуточные слои, проверка сессии, представление, сервисы)
    # выполняется пользователем сеанса fin_app. Прямая подготовка данных в теле теста остаётся за
    # владельцем: в production её аналог — миграции и администрирование, не приложение.
    _orig_request = APIClient.request

    def _request_as_app_role(self, **kwargs):
        from django.conf import settings
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SELECT session_user")
            switch = cur.fetchone()[0] != settings.DB_APP_ROLE
            if switch:
                cur.execute(f'SET SESSION AUTHORIZATION "{settings.DB_APP_ROLE}"')
            if STRICT_APP_ROLE:
                # Запрос сам устанавливает контекст (как в production); контекст тела теста в него не течёт.
                cur.execute("SELECT set_config('app.company_id', '', false), set_config('app.user_id', '', false), "
                            "set_config('app.role', '', false)")
        connection._fin_in_request = True
        try:
            return _orig_request(self, **kwargs)
        finally:
            connection._fin_in_request = False
            if switch and connection.connection is not None and not connection.connection.closed:
                if not connection.needs_rollback:
                    with connection.cursor() as cur:
                        cur.execute("RESET SESSION AUTHORIZATION")

    APIClient.request = _request_as_app_role


_SET_CTX = ("SELECT set_config('app.company_id', %s, false), set_config('app.user_id', %s, false), "
            "set_config('app.role', %s, false)")
# Контекст по умолчанию ставится, только если контекст БД пуст: явный SET/rls_context теста не перебивается.
_SET_DEFAULT_CTX = (
    "SELECT CASE WHEN coalesce(current_setting('app.company_id', true), '') = '' THEN "
    "set_config('app.company_id', %s, false) || set_config('app.user_id', '', false) || "
    "set_config('app.role', 'CEO', false) END"
)


def _mirror_context(execute, sql, params, many, context):
    """execute_wrapper строгого режима: перед запросом переносит контекст компании в контекст БД.

    Явный Python-контекст (company_context) зеркалируется как есть. Если его нет, тело теста работает
    как доверенный серверный код в компании фикстуры `company` (роль CEO) — аналог rls_context, в котором
    в приложении выполняется каждая команда. Чужая компания при этом по-прежнему закрыта RLS.
    """
    import psycopg

    from apps.core.context import get_context

    conn = context["connection"]
    # В прерванной транзакции (до ROLLBACK TO SAVEPOINT) любые запросы запрещены — не вмешиваемся.
    aborted = conn.connection.info.transaction_status == psycopg.pq.TransactionStatus.INERROR
    if conn.needs_rollback or aborted or getattr(conn, "_fin_in_request", False):
        return execute(sql, params, many, context)
    if getattr(conn, "_fin_explicit", 0) > 0:
        # Внутри rls_context контекстом БД управляет само приложение (в том числе пустым — «аноним»).
        return execute(sql, params, many, context)
    ctx = get_context()
    key = (str(ctx.company_id or ""), str(ctx.user_id or ""), ctx.role or "")
    last = getattr(conn, "_fin_mirrored", None)
    default = getattr(conn, "_fin_default", None)
    with conn.cursor() as cur:
        if any(key):
            conn._fin_mirrored = key
            cur.cursor.execute(_SET_CTX, list(key))
        else:
            if last is not None and any(last):  # вышли из явного контекста — он не должен «протечь» дальше
                conn._fin_mirrored = key
                cur.cursor.execute(_SET_CTX, ["", "", ""])
            if default:
                cur.cursor.execute(_SET_DEFAULT_CTX, [default])
    return execute(sql, params, many, context)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "db_owner(reason): тест намеренно действует как владелец схемы (DDL, отключение триггеров, команды "
        "развёртывания и обслуживания) — в строгом режиме TEST_AS_APP_ROLE=2 его тело не переводится под fin_app",
    )
    if STRICT_APP_ROLE:
        _track_explicit_rls_context()


def _track_explicit_rls_context():
    """rls_context сам ставит контекст БД; на время его действия зеркалирование теста отключается."""
    from django.db import connection

    from apps.core import rls

    if getattr(rls, "_fin_tracked", False):
        return
    original = rls.company_context

    @contextmanager
    def tracked(*args, **kwargs):
        connection._fin_explicit = getattr(connection, "_fin_explicit", 0) + 1
        try:
            with original(*args, **kwargs):
                yield
        finally:
            connection._fin_explicit -= 1
            connection._fin_mirrored = ("?",)  # контекст БД восстановлен приложением — пересинхронизировать

    rls.company_context = tracked
    rls._fin_tracked = True


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """Строгий режим: тело теста с БД идёт пользователем сеанса fin_app; фикстуры — под владельцем."""
    uses_db = STRICT_APP_ROLE and item.get_closest_marker("db_owner") is None and any(
        name in item.fixturenames for name in ("db", "transactional_db", "django_db_setup")
    )
    if not uses_db:
        yield
        return
    from django.conf import settings
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute(f'SET SESSION AUTHORIZATION "{settings.DB_APP_ROLE}"')
    connection._fin_mirrored = None
    connection._fin_explicit = 0
    default_company = item.funcargs.get("company") if hasattr(item, "funcargs") else None
    connection._fin_default = str(default_company.pk) if getattr(default_company, "pk", None) else None
    connection.execute_wrappers.append(_mirror_context)
    try:
        yield
    finally:
        if _mirror_context in connection.execute_wrappers:
            connection.execute_wrappers.remove(_mirror_context)
        # В тестах с откатом (db) SET SESSION AUTHORIZATION отменяется вместе с транзакцией теста;
        # в тестах с фиксацией (transactional_db) возвращаем владельца явно.
        try:
            raw = connection.connection
            if raw is not None and not raw.closed and not connection.needs_rollback:
                with connection.cursor() as cur:
                    cur.cursor.execute("RESET SESSION AUTHORIZATION")
                    cur.cursor.execute("SELECT set_config('app.company_id','',false), "
                                       "set_config('app.user_id','',false), set_config('app.role','',false)")
        except Exception:  # noqa: BLE001, S110 — соединение разорвано тестом; следующая фикстура откроет новое
            pass


def make_company(name="ООО «Тестовая компания»"):
    # Настройки и справочники модулей создаёт core.company_bootstrap (сигнал создания компании).
    with as_owner():
        company = Company.objects.create(name=name)
        CompanySettings.unscoped.get_or_create(company=company)
    return company


def make_user(company, role, email=None):
    email = email or f"{role.lower()}-{str(company.pk)[-6:]}@example.test"
    with as_owner():
        return User.objects.create_user(email, TEST_PASSWORD, company=company, role=role, full_name=f"Тест {role}")


@pytest.fixture
def company(db):
    return make_company()


@pytest.fixture
def other_company(db):
    return make_company("ООО «Чужая компания»")


@pytest.fixture
def users(company):
    """Пользователи всех пяти ролей: users["CEO"], users["CASHIER"], …"""
    return {role: make_user(company, role) for role in Role.values}


@pytest.fixture
def ceo(users):
    return users[Role.CEO]


@pytest.fixture
def other_ceo(other_company):
    return make_user(other_company, Role.CEO)


@pytest.fixture
def company_ctx(company):
    """Python-контекст компании для менеджеров моделей (без роли БД)."""
    with company_context(company.pk):
        yield company


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    """Счётчики ограничения частоты живут в кеше — между тестами очищаются."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


def client_for(user, mfa_ok=True, fresh_mfa=True):
    """Клиент с зарегистрированной сессией. Голый client.force_login доступа НЕ даёт:
    SessionGuardMiddleware принимает только сессии, учтённые в identity_user_session."""
    import time

    from apps.identity import sessions

    client = APIClient()
    with as_owner():  # подготовка сессии — не действие приложения
        client.force_login(user)
        session = client.session
        session[MFA_SESSION_KEY] = mfa_ok
        if mfa_ok and fresh_mfa:
            session[MFA_AT_SESSION_KEY] = time.time()
        session.save()
        sessions.register_test_session(session.session_key, user)
    return client


@pytest.fixture
def api_client_for(users):
    """api_client_for("CEO") → клиент с полноценной сессией (пароль + второй фактор)."""

    def _make(role_or_user, mfa_ok=True, fresh_mfa=True):
        user = users[role_or_user] if isinstance(role_or_user, str) else role_or_user
        return client_for(user, mfa_ok, fresh_mfa)

    return _make


@pytest.fixture
def anon_client():
    return APIClient()


def enroll_totp(user):
    """Привязывает подтверждённый второй фактор; возвращает секрет (коды — через totp_code)."""
    import pyotp
    from django.utils import timezone

    from apps.identity import crypto
    from apps.identity.models import TOTPDevice

    secret = pyotp.random_base32()
    with as_owner():
        TOTPDevice.objects.update_or_create(
            user=user,
            defaults={"secret_encrypted": crypto.encrypt(secret), "confirmed_at": timezone.now(), "last_counter": 0},
        )
    return secret


def totp_code(secret, step=0):
    """Действующий код; step=1 — код следующего шага (когда текущий уже использован)."""
    import time

    import pyotp

    return pyotp.TOTP(secret).at(int(time.time()) + 30 * step)

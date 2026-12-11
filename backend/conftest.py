"""Общие фикстуры. Данные вымышленные; реальные финансовые данные в тестах запрещены."""
import pytest
from rest_framework.test import APIClient

from apps.core.context import company_context
from apps.core.models import Company, CompanySettings
from apps.identity.models import Role, User
from apps.identity.permissions import MFA_AT_SESSION_KEY, MFA_SESSION_KEY

TEST_PASSWORD = "Test-password-12345"


def make_company(name="ООО «Тестовая компания»"):
    # Настройки и справочники модулей создаёт core.company_bootstrap (сигнал создания компании).
    company = Company.objects.create(name=name)
    CompanySettings.unscoped.get_or_create(company=company)
    return company


def make_user(company, role, email=None):
    email = email or f"{role.lower()}-{str(company.pk)[-6:]}@example.test"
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

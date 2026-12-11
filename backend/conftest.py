"""Общие фикстуры. Данные вымышленные; реальные финансовые данные в тестах запрещены."""
import pytest
from rest_framework.test import APIClient

from apps.core.context import company_context
from apps.core.models import Company, CompanySettings
from apps.identity.models import Role, User
from apps.identity.permissions import MFA_SESSION_KEY

TEST_PASSWORD = "Test-password-12345"


def make_company(name="ООО «Тестовая компания»"):
    company = Company.objects.create(name=name)
    CompanySettings.unscoped.create(company=company)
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


def client_for(user, mfa_ok=True):
    client = APIClient()
    client.force_login(user)
    session = client.session
    session[MFA_SESSION_KEY] = mfa_ok
    session.save()
    return client


@pytest.fixture
def api_client_for(users):
    """api_client_for("CEO") → клиент с полноценной сессией (пароль + второй фактор)."""

    def _make(role_or_user, mfa_ok=True):
        user = users[role_or_user] if isinstance(role_or_user, str) else role_or_user
        return client_for(user, mfa_ok)

    return _make


@pytest.fixture
def anon_client():
    return APIClient()

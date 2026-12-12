"""Штатный обход компаний фоновыми задачами под ролью приложения (core 0008)."""
import pytest

from apps.core import rls, selectors
from apps.core.models import Company
from apps.core.rls import rls_context
from conftest import as_owner


@pytest.mark.django_db
def test_system_context_sees_all_active_company_ids_without_other_fields(company, other_company):
    with as_owner():  # компании создаёт только владелец схемы (bootstrap_company)
        inactive = Company.objects.create(name="Неактивная (тест)", is_active=False)
    with rls_context(None, None, rls.SYSTEM_ROLE):
        ids = {str(x) for x in selectors.system_company_ids()}
        assert {str(company.pk), str(other_company.pk)} <= ids
        assert str(inactive.pk) not in ids
        # сама таблица компаний под ролью приложения без контекста компании по-прежнему пуста
        assert not Company.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", ""])
def test_user_context_gets_no_company_ids(company, other_company, users, role):
    with rls_context(company.pk, users[role].pk if role else None, role):
        assert selectors.system_company_ids() == []

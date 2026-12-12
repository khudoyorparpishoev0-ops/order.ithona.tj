"""Второй слой: создание учётных записей и смена роли/активности/e-mail — только CEO, проверяет триггер БД."""
import pytest
from django.db import transaction
from django.db.utils import DatabaseError

from apps.core.rls import rls_context
from apps.identity.models import User

NON_CEO = ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_non_ceo_cannot_escalate_or_create_users_at_db_level(company, users, role):
    me = users[role]
    for change in ({"role": "CEO"}, {"is_active": False}, {"email": "x@example.test"}):
        with pytest.raises(DatabaseError, match="ceo_only"), transaction.atomic():
            with rls_context(company.pk, me.pk, role):
                User.objects.filter(pk=me.pk).update(**change)
    with pytest.raises(DatabaseError, match="ceo_only"), transaction.atomic():
        with rls_context(company.pk, me.pk, role):
            User.objects.create_user("new@example.test", "Password-12345", company=company, role="REQUESTER")
    me.refresh_from_db()
    assert me.role == role and me.is_active


@pytest.mark.django_db
def test_non_ceo_can_still_update_own_ordinary_fields(company, users):
    me = users["CASHIER"]
    with rls_context(company.pk, me.pk, "CASHIER"):
        assert User.objects.filter(pk=me.pk).update(language="tg", must_change_password=False) == 1


@pytest.mark.django_db
def test_ceo_context_can_manage_users_at_db_level(company, users):
    with rls_context(company.pk, users["CEO"].pk, "CEO"):
        assert User.objects.filter(pk=users["REQUESTER"].pk).update(role="ACCOUNTANT") == 1
        User.objects.create_user("added@example.test", "Password-12345", company=company, role="REQUESTER")

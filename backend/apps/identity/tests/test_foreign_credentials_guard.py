"""Второй слой: чужой пароль, чужая 2FA и чужие сессии меняет только CEO — проверяет триггер БД (identity 0006)."""
import datetime as dt

import pytest
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.utils import DatabaseError
from django.utils import timezone

from apps.core.rls import rls_context
from apps.identity.models import RecoveryCode, TOTPDevice, User, UserSession
from conftest import as_owner

NON_CEO = ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]


def _session(user, key):
    with as_owner():
        return UserSession.objects.create(user=user, key_hash=key, last_seen_at=timezone.now())


def _denied(company, actor, role, fn, match="ceo_only"):
    with pytest.raises(DatabaseError, match=match), transaction.atomic():
        with rls_context(company.pk, actor.pk, role):
            fn()


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_non_ceo_cannot_touch_other_users_credentials(company, users, role):
    me = users[role]
    victim = users["CASHIER" if role != "CASHIER" else "ACCOUNTANT"]
    sess = _session(victim, f"k-{role}")
    _denied(company, me, role, lambda: User.objects.filter(pk=victim.pk).update(password=make_password("Other-12345!")))
    _denied(company, me, role, lambda: User.objects.filter(pk=victim.pk).update(must_change_password=True))
    _denied(company, me, role, lambda: UserSession.objects.filter(pk=sess.pk).update(ended_at=timezone.now()))
    # D-48/D-49: сессии не удаляет никто из ролей приложения — у fin_app нет права DELETE (отказ раньше триггера).
    _denied(company, me, role, lambda: UserSession.objects.filter(pk=sess.pk).delete(),
            match="permission denied for table identity_user_session")
    _denied(company, me, role, lambda: TOTPDevice.objects.create(user=victim, secret_encrypted="x"))
    _denied(company, me, role, lambda: RecoveryCode.objects.create(user=victim, code_hash=f"h-{role}"))


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_user_manages_own_credentials_and_ceo_manages_others(company, users, role):
    me = users[role]
    own = _session(me, f"own-{role}")
    with rls_context(company.pk, me.pk, role):
        assert User.objects.filter(pk=me.pk).update(password=make_password("Mine-123456!"),
                                                    must_change_password=False) == 1
        assert UserSession.objects.filter(pk=own.pk).update(ended_at=timezone.now()) == 1
    other = _session(me, f"ceo-{role}")
    with rls_context(company.pk, users["CEO"].pk, "CEO"):
        assert User.objects.filter(pk=me.pk).update(must_change_password=True,
                                                    sensitive_locked_until=timezone.now() + dt.timedelta(hours=1)) == 1
        assert UserSession.objects.filter(pk=other.pk).update(ended_at=timezone.now()) == 1


@pytest.mark.django_db
def test_pre_login_context_is_not_blocked(company, users):
    """До входа (пользователь не определён) пароль может перехешироваться при проверке — не блокируется."""
    target = users["ACCOUNTANT"]
    with rls_context(company.pk, None, ""):
        assert User.objects.filter(pk=target.pk).update(password=make_password("Rehash-12345!")) == 1

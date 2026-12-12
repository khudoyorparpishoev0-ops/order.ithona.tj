"""Первичная настройка компании и единственного директора (команда развёртывания)."""
import io

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection

from apps.audit.models import AuditEvent
from apps.core.models import Company, CompanySettings
from apps.identity import mfa
from apps.identity.models import Role, User
from conftest import as_owner

pytestmark = pytest.mark.django_db


def _run(**kwargs):
    out = io.StringIO()
    with as_owner():
        call_command("bootstrap_company", stdout=out, **kwargs)
    return out.getvalue()


def _password(output):
    line = next(ln for ln in output.splitlines() if ln.startswith("Временный пароль"))
    return line.split(": ", 1)[1].strip()


def test_creates_company_settings_and_single_ceo():
    out = _run(name="ООО «Новая»", ceo_email="Director@Example.test", ceo_name="Директор")
    with as_owner():
        company = Company.objects.get(name="ООО «Новая»")
        users = list(User.objects.filter(company=company))
        cs = CompanySettings.unscoped.get(company=company)
        events = list(AuditEvent.objects.filter(company_id=company.pk, action="company.bootstrapped"))
    assert len(users) == 1, "создаётся только директор, других учётных записей нет"
    ceo = users[0]
    assert (ceo.role, ceo.email, ceo.is_active) == (Role.CEO, "director@example.test", True)
    assert ceo.must_change_password is True
    assert not mfa.is_enrolled(ceo), "второй фактор привязывает сам директор при первом входе"
    assert str(cs.accountant_self_close_limit) == "0.00"
    password = _password(out)
    assert ceo.check_password(password) and len(password) >= 20
    assert len(events) == 1
    assert password not in str(events[0].data), "пароль не попадает в аудит"
    assert events[0].actor_role == "SYSTEM"


def test_refuses_when_active_ceo_exists(company, ceo):
    with as_owner():
        before = User.objects.count()
    with pytest.raises(CommandError, match="уже есть активный"):
        _run(company_id=str(company.pk), ceo_email="second@example.test")
    with as_owner():
        assert User.objects.count() == before


def test_existing_company_without_ceo_gets_one(company):
    out = _run(company_id=str(company.pk), ceo_email="first@example.test")
    with as_owner():
        assert User.objects.filter(company=company, role=Role.CEO, is_active=True).count() == 1
    assert "first@example.test" in out


def test_refuses_duplicate_name_and_taken_email(company, ceo):
    with pytest.raises(CommandError, match="--company-id"):
        _run(name=company.name, ceo_email="x@example.test")
    with pytest.raises(CommandError, match="уже существует"):
        _run(name="ООО «Ещё одна»", ceo_email=ceo.email)
    with as_owner():
        assert not Company.objects.filter(name="ООО «Ещё одна»").exists(), "отказ откатывает и компанию"


def test_refuses_under_application_role():
    with as_owner():
        with connection.cursor() as cur:
            cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        try:
            with pytest.raises(CommandError, match="ролью-владельцем"):
                call_command("bootstrap_company", name="ООО «Нельзя»", ceo_email="n@example.test",
                             stdout=io.StringIO())
        finally:
            with connection.cursor() as cur:
                cur.execute("RESET ROLE")
        assert not Company.objects.filter(name="ООО «Нельзя»").exists()

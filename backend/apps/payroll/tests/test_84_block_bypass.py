"""№84: удержание долга по подотчёту заблокировано, пока CEO не ввёл законодательный предел.
Проверяются пути обхода: настройки по умолчанию, другие роли, снятие предела, автоматическое удержание
при утверждении и выплате ведомости, параллельное снятие предела. Данные вымышленные."""
import pytest

from apps.core.api_errors import DomainError
from apps.core.rls import rls_context
from apps.ledger.models import JournalEntry
from apps.payroll import services
from apps.payroll.models import PayrollLine, PayrollSettings, PayrollWithholding
from apps.payroll.tests.test_decisions_83_84 import accountable_setup, ask
from apps.requests.tests.conftest import D, as_user
from apps.treasury.tests.test_concurrency import run_parallel
from conftest import client_for

DB = pytest.mark.django_db


def withholding_entries():
    return JournalEntry.unscoped.filter(source_type="payroll_withholding")


@DB
def test_default_settings_have_no_limit(env):
    """Ни миграция, ни создание компании не задают предел — система норм РТ не выдумывает."""
    assert not PayrollSettings.unscoped.filter(company=env.company).exclude(
        withholding_limit_percent__isnull=True).exists()
    with as_user(env.ceo):
        assert services.settings_row() is None or services.settings_row().withholding_limit_percent is None
    assert client_for(env.ceo).get("/api/v1/payroll-settings").json()["withholding_limit_percent"] is None


@DB
def test_no_automatic_withholding_on_sheet_approval(env):
    """Долг по подотчёту есть, ведомость утверждена — удержаний и проводок 2030/1100 без решения CEO нет."""
    emp, req, row, sheet = accountable_setup(env)
    assert not PayrollWithholding.unscoped.exists()
    assert not withholding_entries().exists()
    line = PayrollLine.unscoped.get(sheet=sheet, employee=emp)
    assert line.withheld == D("0.00")
    assert line.to_pay == line.accrued + line.bonus - line.deduction - line.advance_offset


@DB
def test_cleared_limit_blocks_again(env):
    emp, req, row, sheet = accountable_setup(env)
    w = ask(env, sheet, emp, req, "100.00")
    with as_user(env.ceo):
        services.set_withholding_limit(D("20.00"), "Тестовое значение")
        services.set_withholding_limit(None, "Предел снят до проверки юристом")
        with pytest.raises(DomainError) as exc:
            services.approve_withholding(w.pk)
    assert exc.value.code == "withholding_limit_not_configured"
    assert PayrollWithholding.unscoped.get(pk=w.pk).status == "REQUESTED"
    assert not withholding_entries().exists()


@DB
@pytest.mark.parametrize("bad", ["0", "0.00", "100.01", "-5", "20.001", "NaN"])
def test_invalid_limit_values_rejected(env, bad):
    ceo = client_for(env.ceo)
    r = ceo.put("/api/v1/payroll-settings", {"withholding_limit_percent": bad, "reason": "Тест"}, format="json")
    assert r.status_code in (400, 422), r.content
    assert client_for(env.ceo).get("/api/v1/payroll-settings").json()["withholding_limit_percent"] is None


@DB
def test_other_roles_cannot_set_limit_or_approve(env):
    emp, req, row, sheet = accountable_setup(env)
    w = ask(env, sheet, emp, req, "100.00")
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        c = client_for(user)
        assert c.put("/api/v1/payroll-settings", {"withholding_limit_percent": "20.00", "reason": "x"},
                     format="json").status_code == 404
        assert c.post(f"/api/v1/payroll-withholdings/{w.pk}/approve",
                      HTTP_IDEMPOTENCY_KEY=f"k-{w.pk}-{user.pk}").status_code == 404
        with as_user(user):
            with pytest.raises(DomainError):
                services.set_withholding_limit(D("20.00"), "попытка")
    assert client_for(env.ceo).get("/api/v1/payroll-settings").json()["withholding_limit_percent"] is None
    assert not withholding_entries().exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.concurrency
def test_parallel_clear_limit_and_approve_is_consistent(env):
    """Снятие предела и утверждение одновременно: либо утверждение прошло до снятия, либо отклонено.
    Утверждения при уже снятом пределе (перечитывается под блокировкой настроек) не бывает."""
    emp, req, row, sheet = accountable_setup(env)
    with as_user(env.ceo):
        services.set_withholding_limit(D("20.00"), "Тестовое значение")
    w = ask(env, sheet, emp, req, "100.00")

    def approve():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.approve_withholding(w.pk)

    def clear():
        with rls_context(env.company.pk, env.ceo.pk, "CEO"):
            return services.set_withholding_limit(None, "Снят параллельно")

    results = run_parallel([approve, clear])
    assert isinstance(results[1], PayrollSettings), results
    if isinstance(results[0], Exception):
        assert isinstance(results[0], DomainError) and results[0].code == "withholding_limit_not_configured"
        assert not withholding_entries().exists()
    else:
        assert results[0].status == "APPROVED" and withholding_entries().count() == 1

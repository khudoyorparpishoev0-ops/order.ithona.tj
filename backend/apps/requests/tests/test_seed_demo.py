"""seed_demo: синтетическая компания создаётся только через сервисы, идемпотентно, не в PRODUCTION."""
import pytest
from django.core.management import CommandError, call_command

from apps.ledger.models import EntryLine, JournalEntry
from apps.requests import demo_seed
from apps.requests.models import PaymentRequest
from conftest import as_owner

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _storage(settings, tmp_path):
    settings.DOCUMENTS_STORAGE = "local"
    settings.DOCUMENTS_ROOT = str(tmp_path / "documents")
    settings.DOCUMENTS_SCANNER = "null"
    settings.DOCUMENTS_SCAN_FAIL_CLOSED = False


def _run():
    with as_owner():
        call_command("seed_demo")


def _snapshot():
    with as_owner():
        from apps.core.models import Company
        main = Company.objects.get(name=demo_seed.DEMO_COMPANY)
        other = Company.objects.get(name=demo_seed.DEMO_OTHER_COMPANY)
        entries = list(JournalEntry.unscoped.filter(company=main).values_list("operation_type", flat=True))
        return main, other, sorted(entries), PaymentRequest.unscoped.filter(company=main).count(), \
            JournalEntry.unscoped.filter(company=other).count()


def test_seed_creates_balanced_book_through_services_and_is_idempotent(monkeypatch):
    monkeypatch.setenv("FIN_ENV", "staging")
    _run()
    main, other, ops, requests, other_entries = _snapshot()
    assert requests == 4 and other_entries == 1
    # Ожидаемый состав по матрице проводок: 3 начальных остатка; аванс заказчика на 1005 и приёмка с автозачётом
    # аванса; оплата кассиром (Дт 1210) и признание расхода по проверенной накладной с зачётом аванса поставщику;
    # выдача под отчёт через деньги в пути (отправка + получение); закупка в долг (Дт расход / Кт 2010).
    assert ops == sorted(["OPENING_PROVISIONAL"] * 3 + ["CUST_ADVANCE", "REVENUE_ACCEPT", "ADVANCE_OFFSET",
                                                        "PAY_CASHIER", "EXPENSE_RECOGNIZE", "SUP_OFFSET",
                                                        "ADV_ISSUE_SEND", "ADV_ISSUE_RECEIVE",
                                                        "PURCHASE_ON_CREDIT"]), ops
    with as_owner():
        for e in JournalEntry.unscoped.filter(company=main):
            rows = EntryLine.unscoped.filter(entry=e)
            assert rows.count() >= 2
            debit = sum(r.amount_base for r in rows if r.side == "DEBIT")
            credit = sum(r.amount_base for r in rows if r.side == "CREDIT")
            assert debit == credit and debit > 0, e.operation_type
    _run()  # повтор не создаёт дублей
    assert _snapshot()[2:] == (ops, requests, other_entries)


def test_seed_refuses_in_production(monkeypatch):
    monkeypatch.setenv("FIN_ENV", "production")
    with pytest.raises(CommandError, match="PRODUCTION"):
        _run()
    from apps.core.models import Company
    with as_owner():
        assert not Company.objects.filter(name=demo_seed.DEMO_COMPANY).exists()


def test_seed_companies_are_isolated(monkeypatch):
    """Вторая компания не видит данных первой под ролью приложения (RLS)."""
    monkeypatch.setenv("FIN_ENV", "staging")
    _run()
    main, other, *_ = _snapshot()
    from apps.core.context import company_context
    from apps.identity.models import User
    with as_owner():
        beta_ceo = User.objects.get(email="demo-beta-ceo@example.test")
    with company_context(other.pk, beta_ceo.pk, "CEO"):
        assert not JournalEntry.objects.filter(company=main).exists()
        assert JournalEntry.objects.count() == 1


@pytest.mark.parametrize("env,debug", [
    (None, True), ("", True), ("production", True), ("prod", True), ("prd", True), ("live", True),
    ("PRODUCTION ", True), ("test", True), ("development", False), (None, False), ("prd", False),
])
def test_check_env_refuses_outside_allow_list(monkeypatch, settings, env, debug):
    """F-SD1: белый список — только явный development/staging; при DEBUG=False только staging."""
    settings.DEBUG = debug
    if env is None:
        monkeypatch.delenv("FIN_ENV", raising=False)
    else:
        monkeypatch.setenv("FIN_ENV", env)
    with pytest.raises(demo_seed.SeedRefused):
        demo_seed.check_env()


@pytest.mark.parametrize("env,debug", [("development", True), ("staging", True), ("staging", False),
                                       (" Staging ", False)])
def test_check_env_allows(monkeypatch, settings, env, debug):
    settings.DEBUG = debug
    monkeypatch.setenv("FIN_ENV", env)
    assert demo_seed.check_env() == env.strip().lower()


def test_seed_refused_without_fin_env_creates_nothing(monkeypatch, settings):
    settings.DEBUG = False
    monkeypatch.delenv("FIN_ENV", raising=False)
    with pytest.raises(CommandError, match="не задан"):
        _run()
    from apps.core.models import Company
    with as_owner():
        assert not Company.objects.filter(name=demo_seed.DEMO_COMPANY).exists()


def test_demo_budget_approved_via_service_with_audit(monkeypatch):
    """F-SD2: бюджет демо-проекта утверждён сервисом (аудит), повтор не создаёт новых версий."""
    monkeypatch.setenv("FIN_ENV", "staging")
    _run()
    _run()
    from apps.audit.models import AuditEvent
    from apps.projects.models import Budget
    with as_owner():
        main = _snapshot()[0]
        budgets = list(Budget.unscoped.filter(company=main))
        assert [(b.version, b.status) for b in budgets] == [(1, "APPROVED")]
        actions = list(AuditEvent.objects.filter(company=main, object_id=str(budgets[0].pk))
                       .values_list("action", flat=True))
        assert "budget.created" in actions and "budget.approved" in actions, actions

"""Независимая проверка изоляции компаний на уровне БД (роль fin_app, RLS).

Страж: любая новая таблица с company_id без ENABLE + FORCE ROW LEVEL SECURITY и политики — падение теста.
"""

import datetime as dt
from decimal import Decimal

import pytest
from backend_fixtures import as_owner
from django.apps import apps
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.audit import services as audit
from apps.core.models import Company, CompanySettings, FxRate, Sequence
from apps.core.rls import rls_context

# Таблицы с company_id, намеренно оставленные без RLS: каждое исключение — с обоснованием и находкой.
RLS_EXEMPT: dict[str, str] = {}  # исключений нет: identity_user закрыта RLS (D-02 исправлен)


def company_tables() -> list[str]:
    out = []
    for model in apps.get_models():
        if model is Company or model._meta.proxy or not model._meta.managed:
            continue
        for f in model._meta.get_fields():
            if getattr(f, "column", None) == "company_id":
                out.append(model._meta.db_table)
    return sorted(set(out))


def _rls_state(table):
    with connection.cursor() as cur:
        cur.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", [table])
        enabled, forced = cur.fetchone()
        cur.execute(
            "SELECT count(*) FROM pg_policies WHERE tablename = %s AND permissive = 'PERMISSIVE' "
            "AND qual LIKE '%%app.company_id%%'",
            [table],
        )
        return enabled, forced, cur.fetchone()[0]


@pytest.mark.django_db
def test_every_company_table_has_forced_rls():
    tables = company_tables()
    assert tables, "не найдено ни одной таблицы с company_id — обнаружение сломано"
    problems = []
    for t in tables:
        if t in RLS_EXEMPT:
            continue
        enabled, forced, policies = _rls_state(t)
        if not (enabled and forced and policies >= 1):
            problems.append(f"{t}: enabled={enabled} forced={forced} company_policies={policies}")
    assert not problems, "таблицы компании без полной RLS:\n" + "\n".join(problems)


@pytest.mark.django_db
def test_rls_exemptions_are_still_needed():
    """Исключение, ставшее ненужным (RLS включили), надо убрать из списка."""
    for t in RLS_EXEMPT:
        enabled, forced, _ = _rls_state(t)
        assert not (enabled and forced), f"{t}: RLS уже включена — уберите из RLS_EXEMPT"


@pytest.mark.django_db
def test_app_role_cannot_bypass_rls():
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname='fin_app'")
        assert cur.fetchone() == (False, False, False, False)


def _seed(company, other):
    """Подготовка данных двух компаний — от имени владельца схемы (как фикстуры), проверки — под fin_app."""
    with as_owner():
        _seed_rows(company, other)


def _seed_rows(company, other):
    for c in (company, other):
        FxRate.unscoped.create(
            company=c, currency_id="USD", rate=Decimal("10.90000000"), rate_date=dt.date(2027, 1, 5), source="MANUAL"
        )
        Sequence.unscoped.create(company=c, key="probe", year=2027, value=1)
        audit.record("probe.seed", company_id=c.pk)


@pytest.mark.django_db
def test_no_foreign_rows_visible_in_any_company_table(company, other_company):
    _seed(company, other_company)
    tables = [t for t in company_tables() if t not in RLS_EXEMPT]
    with as_owner(), connection.cursor() as cur:  # наблюдатель-владелец: чужие строки действительно есть
        owner_foreign = {}
        for t in tables:
            cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id = %s', [other_company.pk])
            owner_foreign[t] = cur.fetchone()[0]
    # Проверка не пустая: владелец видит чужие строки хотя бы в засеянных таблицах.
    assert owner_foreign["core_fx_rate"] and owner_foreign["core_sequence"] and owner_foreign["audit_event"]
    assert owner_foreign["core_company_settings"]
    with rls_context(company.pk, role="CEO"):
        with connection.cursor() as cur:
            cur.execute("SELECT current_user")
            assert cur.fetchone()[0] == "fin_app"
            for t in tables:
                cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id IS DISTINCT FROM %s', [company.pk])
                assert cur.fetchone()[0] == 0, f"{t}: под контекстом компании видны чужие строки"
                cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id = %s', [other_company.pk])
                assert cur.fetchone()[0] == 0, t


@pytest.mark.django_db
@pytest.mark.db_owner(
    "тест сам переключается на fin_app с пустым контекстом; контекст по умолчанию строгого режима его не подставляет"
)
def test_app_role_without_company_context_sees_no_company_rows(company, other_company):
    _seed(company, other_company)
    tables = [t for t in company_tables() if t not in RLS_EXEMPT]
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('app.company_id', '', true)")
            cur.execute("SET LOCAL ROLE fin_app")
            try:
                for t in tables:
                    cur.execute(f'SELECT count(*) FROM "{t}" WHERE company_id IS NOT NULL')
                    assert cur.fetchone()[0] == 0, f"{t}: без контекста компании видны строки"
            finally:
                cur.execute("RESET ROLE")


@pytest.mark.django_db
@pytest.mark.parametrize("table", ["core_fx_rate", "core_sequence", "core_company_settings"])
def test_cannot_move_or_insert_row_into_foreign_company(company, other_company, table):
    _seed(company, other_company)
    sql = {
        "core_fx_rate": "INSERT INTO core_fx_rate (id, company_id, currency_id, rate, rate_date, source, created_at) "
        "VALUES (gen_random_uuid(), %s, 'USD', 11, '2027-01-06', 'MANUAL', now())",
        "core_sequence": "UPDATE core_sequence SET company_id = %s WHERE key = 'probe'",
        "core_company_settings": "UPDATE core_company_settings SET company_id = %s",
    }[table]
    with pytest.raises(DatabaseError):
        with rls_context(company.pk, role="CEO"):
            with connection.cursor() as cur:
                cur.execute(sql, [other_company.pk])


@pytest.mark.django_db
def test_foreign_rows_cannot_be_updated_or_deleted(company, other_company):
    _seed(company, other_company)
    with rls_context(company.pk, role="CEO"):
        with connection.cursor() as cur:
            cur.execute("UPDATE core_sequence SET value = 999 WHERE company_id = %s", [other_company.pk])
            assert cur.rowcount == 0
            cur.execute("DELETE FROM core_sequence WHERE company_id = %s", [other_company.pk])
            assert cur.rowcount == 0
    with as_owner():  # наблюдатель проверяет чужую строку вне RLS
        assert Sequence.unscoped.get(company=other_company, key="probe").value == 1


@pytest.mark.django_db
def test_settings_row_of_other_company_not_readable_via_orm(company, other_company):
    with rls_context(company.pk, role="ACCOUNTANT"):
        assert CompanySettings.unscoped.filter(company=other_company).count() == 0
        assert CompanySettings.unscoped.count() == 1


@pytest.mark.django_db
def test_rls_context_preserves_original_db_error(company):
    """Ошибка БД внутри rls_context должна дойти до вызывающего кода в исходном виде."""
    with pytest.raises(DatabaseError, match="does not exist"):
        with rls_context(company.pk, role="CEO"):
            with connection.cursor() as cur:
                cur.execute("SELECT * FROM no_such_table_probe")


@pytest.mark.django_db
def test_system_audit_events_hidden_from_company_context(company):
    with as_owner():  # подготовка: системное событие без компании
        audit.record("auth.login_failed", company_id=None, data={"email": "someone@example.test"})
    with rls_context(company.pk, role="ACCOUNTANT"):
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM audit_event WHERE company_id IS NULL")
            assert cur.fetchone()[0] == 0

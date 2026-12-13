"""Мутационная проверка изоляции компаний (MASTER NIGHT COMMAND §4).

На тестовой копии БД защита намеренно ломается (RLS выключается; политика по компании заменяется на
USING (true)), и проверяется, что и поведенческий зонд (настоящее соединение роли приложения), и статическая
проверка check_db_security это обнаруживают. После каждой мутации защита восстанавливается и зонд снова
показывает ноль чужих строк. Только тестовая база этого прогона; рабочие базы не затрагиваются.
"""
import secrets
import uuid

import psycopg
import pytest
from django.db import connection

from apps.audit import services as audit
from apps.core import rls
from conftest import as_owner, make_company, make_user

TABLE = "audit_event"


@pytest.fixture
def app_conn():
    name, password = f"fin_m_{uuid.uuid4().hex[:12]}", secrets.token_urlsafe(18)
    with as_owner(), connection.cursor() as cur:
        cur.execute(f"CREATE ROLE {name} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE fin_app "
                    f"PASSWORD '{password}'")
    cfg = connection.settings_dict
    conn = psycopg.connect(dbname=cfg["NAME"], user=name, password=password, host=cfg["HOST"], port=cfg["PORT"],
                           autocommit=True)
    try:
        yield conn
    finally:
        conn.close()
        with as_owner(), connection.cursor() as cur:
            cur.execute(f"DROP ROLE IF EXISTS {name}")


def _foreign_visible(conn, own, foreign) -> int:
    """Сколько строк чужой компании видно роли приложения в контексте своей компании."""
    with conn.transaction():
        conn.execute("SELECT set_config('app.company_id', %s, true), set_config('app.role', 'CEO', true)",
                     [str(own)])
        return conn.execute(f"SELECT count(*) FROM {TABLE} WHERE company_id = %s", [foreign]).fetchone()[0]


def _owner(sql, params=None):
    with as_owner(), connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def _static_problems():
    with as_owner():
        return [p for p in rls.db_role_problems() if TABLE in p]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_isolation_probe_catches_disabled_rls_and_open_policy(app_conn):
    a, b = make_company("ООО «Мутация А»"), make_company("ООО «Мутация Б»")
    ceo_a, ceo_b = make_user(a, "CEO"), make_user(b, "CEO")
    for c, u in ((a, ceo_a), (b, ceo_b)):
        with rls.rls_context(c.pk, u.pk, "CEO"):
            audit.record("test.mutation", object_type="probe")
    assert _foreign_visible(app_conn, a.pk, b.pk) == 0
    assert _static_problems() == []
    qual, check = _owner("SELECT qual, with_check FROM pg_policies WHERE tablename = %s "
                         "AND policyname = 'company_isolation'", [TABLE])[0]
    try:
        # Мутация 1: RLS выключена на таблице.
        _owner(f"ALTER TABLE {TABLE} DISABLE ROW LEVEL SECURITY")
        assert _foreign_visible(app_conn, a.pk, b.pk) >= 1, "зонд не заметил выключенную RLS"
        assert any("RLS не включена" in p for p in _static_problems())
        _owner(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        assert _foreign_visible(app_conn, a.pk, b.pk) == 0

        # Мутация 2: RLS включена, но политика по компании открыта (USING (true)).
        _owner(f"ALTER POLICY company_isolation ON {TABLE} USING (true) WITH CHECK (true)")
        assert _foreign_visible(app_conn, a.pk, b.pk) >= 1, "зонд не заметил открытую политику"
        assert any("нет политики изоляции" in p for p in _static_problems())
    finally:
        _owner(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        _owner(f"ALTER POLICY company_isolation ON {TABLE} USING ({qual}) WITH CHECK ({check})")
    # Защита восстановлена.
    assert _foreign_visible(app_conn, a.pk, b.pk) == 0
    assert _static_problems() == []

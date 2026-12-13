"""Независимая мутационная проверка изоляции (AGENT-05) — дополняет apps/core/tests/test_isolation_mutation.py.

PostgreSQL объединяет разрешающие (PERMISSIVE) политики через OR: одна лишняя политика `USING (true)` рядом
с `company_isolation` открывает таблицу всем компаниям. Статическая проверка обязана это видеть (D-45)."""
import pytest
from backend_fixtures import as_owner
from django.db import connection

from apps.core import rls

pytestmark = pytest.mark.django_db
TABLE = "importer_import_batch"


def _owner(sql):
    with as_owner(), connection.cursor() as cur:
        cur.execute(sql)


def _problems():
    with as_owner():
        return [p for p in rls.db_role_problems() if TABLE in p]


def test_no_force_is_detected():
    assert _problems() == []
    _owner(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    try:
        assert _problems(), "снятие FORCE не обнаружено"
    finally:
        _owner(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    assert _problems() == []


def test_d45_extra_permissive_policy_is_detected():
    """D-45: до исправления падает — db_role_problems не видит лишнюю разрешающую политику."""
    _owner(f"CREATE POLICY zz_open ON {TABLE} AS PERMISSIVE FOR SELECT USING (true)")
    try:
        found = _problems()
    finally:
        _owner(f"DROP POLICY zz_open ON {TABLE}")
    assert found, "лишняя политика USING (true) открывает таблицу всем компаниям, проверка её не видит"


def _with_policy(create_sql, drop_sql):
    _owner(create_sql)
    try:
        return _problems()
    finally:
        _owner(drop_sql)


def test_d45_all_policy_with_check_true_is_detected():
    """Политика ALL с открытым WITH CHECK позволяет записывать строки в чужую компанию."""
    with as_owner(), connection.cursor() as cur:
        cur.execute("SELECT with_check FROM pg_policies WHERE tablename = %s AND policyname = 'company_isolation'",
                    [TABLE])
        check = cur.fetchone()[0]
    found = _with_policy(f"ALTER POLICY company_isolation ON {TABLE} WITH CHECK (true)",
                         f"ALTER POLICY company_isolation ON {TABLE} WITH CHECK ({check})")
    assert found, "WITH CHECK (true) у политики company_isolation не обнаружен"


def test_d45_policy_for_group_role_of_app_is_detected():
    """Политика на групповую роль, в которую входит роль приложения, действует для неё же."""
    from django.conf import settings

    app = settings.DB_APP_ROLE
    _owner("DO $$BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zz_fin_grp') "
           "THEN CREATE ROLE zz_fin_grp NOLOGIN; END IF; END$$")
    _owner(f'GRANT zz_fin_grp TO "{app}"')
    try:
        found = _with_policy(f"CREATE POLICY zz_grp ON {TABLE} FOR SELECT TO zz_fin_grp USING (true)",
                             f"DROP POLICY zz_grp ON {TABLE}")
    finally:
        _owner(f'REVOKE zz_fin_grp FROM "{app}"')
        _owner("DROP ROLE zz_fin_grp")
    assert found, "разрешающая политика на групповую роль роли приложения не обнаружена"


def test_d45_textual_mention_of_company_id_is_not_enough():
    """Условие, лишь упоминающее app.company_id, но истинное всегда, не должно считаться изоляцией."""
    found = _with_policy(f"CREATE POLICY zz_txt ON {TABLE} FOR SELECT "
                         "USING (current_setting('app.company_id', true) IS NOT NULL OR true)",
                         f"DROP POLICY zz_txt ON {TABLE}")
    assert found, "политика с текстом app.company_id, но USING ≡ true, не обнаружена"

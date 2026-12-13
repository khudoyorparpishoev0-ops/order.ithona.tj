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

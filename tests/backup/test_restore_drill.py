"""T-36 (уровень PostgreSQL): копия восстанавливается, данные и защита совпадают, цепочка аудита цела.

Не покрывает production-контур: шифрование копий, внешнее хранилище, расписание, восстановление файлов документов.
"""

import datetime as dt
import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from backend_fixtures import as_owner
from django.db import connection
from psycopg.rows import dict_row

from apps.audit import services as audit
from apps.audit.models import AuditEvent
from apps.core.models import FxRate, Sequence

SCRIPT = Path(__file__).with_name("restore_drill.sh")
pytestmark = [pytest.mark.backup, pytest.mark.django_db(transaction=True, serialized_rollback=True)]


def _env():
    s = connection.settings_dict
    return {
        **os.environ,
        "PGHOST": s["HOST"] or "127.0.0.1",
        "PGPORT": str(s["PORT"] or 5432),
        "PGUSER": s["USER"],
        "PGPASSWORD": s["PASSWORD"],
        "KEEP_RESTORED": "1",
    }


@pytest.fixture
def restored(company, other_company):
    if not all(shutil.which(x) for x in ("pg_dump", "pg_restore", "createdb", "dropdb", "psql")):
        pytest.skip("клиентские утилиты PostgreSQL не установлены")
    for i, c in enumerate((company, other_company)):
        FxRate.unscoped.create(
            company=c, currency_id="USD", rate=Decimal("10.9") + i, rate_date=dt.date(2027, 1, 5), source="MANUAL"
        )
        Sequence.unscoped.create(company=c, key="probe", year=2027, value=1)
        for n in range(6):
            audit.record("probe.backup", company_id=c.pk, data={"n": n, "текст": "проверка кириллицы"})
    src = connection.settings_dict["NAME"]
    dst = f"{src}_restore_drill"
    proc = subprocess.run([str(SCRIPT), src, dst], env=_env(), capture_output=True, text=True, timeout=180)
    print(proc.stdout, proc.stderr)
    try:
        yield proc, dst
    finally:
        subprocess.run(["dropdb", "--if-exists", dst], env=_env(), check=False)


def _connect(db):
    s = connection.settings_dict
    return psycopg.connect(
        host=s["HOST"] or "127.0.0.1",
        port=s["PORT"] or 5432,
        user=s["USER"],
        password=s["PASSWORD"],
        dbname=db,
        autocommit=True,
        row_factory=dict_row,
    )


def test_dump_restore_roundtrip_and_audit_chain(restored, company, other_company):
    proc, dst = restored
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RESTORE_DRILL_OK" in proc.stdout
    with _connect(dst) as conn:
        # Цепочка аудита пересчитывается по строкам ВОССТАНОВЛЕННОЙ БД.
        for c in (company, other_company):
            rows = conn.execute("SELECT * FROM audit_event WHERE company_id = %s ORDER BY seq", [c.pk]).fetchall()
            with as_owner():  # число событий исходной БД — глазами наблюдателя, вне RLS
                expected = AuditEvent.objects.filter(company_id=c.pk).count()
            assert len(rows) == expected >= 6
            prev = None
            for row in rows:
                ev = AuditEvent(**row)
                assert ev.hash == audit.compute_hash(ev), f"seq {ev.seq}: хеш не сходится после восстановления"
                if prev is not None:
                    assert ev.prev_hash == prev.hash
                prev = ev
        # Защита пережила восстановление: журнал и курсы по-прежнему неизменяемы.
        for table in ("audit_event", "core_fx_rate"):
            with pytest.raises(psycopg.Error, match="immutable_row"):
                conn.execute(f"UPDATE {table} SET created_at = now()")


def test_restored_db_keeps_app_role_rights_and_isolation(restored, company, other_company):
    """После восстановления: роль приложения без SUPERUSER/BYPASSRLS, RLS с FORCE на таблицах компаний,
    гранты роли приложения на месте и она видит только свою компанию (замечание AGENT-02)."""
    from django.conf import settings

    proc, dst = restored
    assert proc.returncode == 0, proc.stdout + proc.stderr
    app = settings.DB_APP_ROLE
    with _connect(dst) as conn:
        role = conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", [app]).fetchone()
        assert role == {"rolsuper": False, "rolbypassrls": False}
        weak = conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'company_id' AND NOT a.attisdropped "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"
        ).fetchall()
        assert weak == [], weak
        for table in ("audit_event", "core_fx_rate", "core_sequence"):
            got = conn.execute("SELECT has_table_privilege(%s, %s, 'SELECT') AS ok", [app, table]).fetchone()
            assert got["ok"], f"{table}: права роли приложения потеряны при восстановлении"
        with conn.transaction():
            conn.execute(f'SET LOCAL ROLE "{app}"')
            conn.execute("SELECT set_config('app.company_id', %s, true), set_config('app.role', 'CEO', true)",
                         [str(company.pk)])
            seen = conn.execute("SELECT DISTINCT company_id FROM core_fx_rate").fetchall()
            foreign = conn.execute("SELECT count(*) AS n FROM audit_event WHERE company_id = %s",
                                   [other_company.pk]).fetchone()
        assert {r["company_id"] for r in seen} == {company.pk}
        assert foreign["n"] == 0


def test_drill_detects_divergence(restored):
    """Отрицательный контроль: сверка действительно сравнивает данные, а не всегда говорит «ОК»."""
    proc, dst = restored
    assert proc.returncode == 0
    src = connection.settings_dict["NAME"]
    with _connect(dst) as conn:
        conn.execute("UPDATE core_sequence SET value = value + 1")
        assert conn.execute("SELECT count(*) AS n FROM core_sequence").fetchone()["n"] > 0
    again = subprocess.run([str(SCRIPT), src, dst], env={**_env(), "COMPARE_ONLY": "1"}, capture_output=True, text=True)
    assert again.returncode == 2 and "данные не совпали" in again.stdout

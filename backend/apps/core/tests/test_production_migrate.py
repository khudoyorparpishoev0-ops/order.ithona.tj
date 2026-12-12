"""Миграции в схеме production: `migrate --database owner`, приложение соединено отдельной ролью.

Регрессия, найденная запуском контейнеров в CI (12.12.2026): миграция данных писала через соединение
по умолчанию (роль приложения) и падала с «permission denied». Здесь роль соединения по умолчанию —
временная роль БЕЗ каких-либо прав: любая запись миграции мимо владельца сразу даёт ошибку.
"""
import os
import subprocess
import sys
import uuid

import psycopg
import pytest
from django.conf import settings
from django.db import connection

pytestmark = pytest.mark.django_db


def _admin():
    s = connection.settings_dict
    return psycopg.connect(dbname="postgres", user=s["USER"], password=s["PASSWORD"], host=s["HOST"] or "127.0.0.1",
                           port=s["PORT"] or 5432, autocommit=True)


def test_migrate_as_owner_never_writes_through_app_connection():
    suffix = uuid.uuid4().hex[:8]
    db, role, pw = f"{connection.settings_dict['NAME']}_prodmig_{suffix}", f"probe_noprivs_{suffix}", uuid.uuid4().hex
    with _admin() as conn:
        conn.execute(f'CREATE ROLE "{role}" LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD %s'.replace("%s", f"'{pw}'"))
        conn.execute(f'CREATE DATABASE "{db}"')
    try:
        env = {**os.environ, "DJANGO_DEBUG": "1", "DB_APP_ROLE_LOGIN": "1", "DB_NAME": db,
               "DB_APP_USER": role, "DB_APP_PASSWORD": pw}
        env.pop("TEST_AS_APP_ROLE", None)
        result = subprocess.run([sys.executable, "manage.py", "migrate", "--database", "owner", "--noinput"],
                                cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=600)
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-4000:]
        s = connection.settings_dict
        with psycopg.connect(dbname=db, user=s["USER"], password=s["PASSWORD"], host=s["HOST"] or "127.0.0.1",
                             port=s["PORT"] or 5432) as conn:
            assert conn.execute("SELECT count(*) FROM core_currency").fetchone()[0] == 6
    finally:
        with _admin() as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            conn.execute(f'DROP ROLE IF EXISTS "{role}"')

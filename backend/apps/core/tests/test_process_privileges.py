"""R-93 (вариант 4): check_db_security проверяет учётную запись процесса (session_user), а не только роль.

Роли создаются отдельным соединением владельца в режиме autocommit (роли кластера видны другим
соединениям только после фиксации) и удаляются в конце; проверка идёт настоящим соединением этой роли.
"""
import secrets
import uuid

import psycopg
import pytest
from django.db import connection

from apps.core.rls import process_privilege_problems

pytestmark = [pytest.mark.django_db, pytest.mark.db_owner("создаёт роли кластера и соединяется ими")]


def _dsn(user, password):
    s = connection.settings_dict
    return dict(host=s["HOST"] or "127.0.0.1", port=s["PORT"] or 5432, dbname=s["NAME"], user=user,
                password=password)


@pytest.fixture
def make_role():
    s = connection.settings_dict
    admin = psycopg.connect(**_dsn(s["USER"], s["PASSWORD"]), autocommit=True)
    created = []

    def make(extra_sql):
        name = f"t_r93_{uuid.uuid4().hex[:10]}"
        pw = secrets.token_hex(12)
        admin.execute(f'CREATE ROLE "{name}" LOGIN NOINHERIT PASSWORD %s'.replace("%s", f"'{pw}'"))
        created.append(name)
        for stmt in extra_sql:
            admin.execute(stmt.format(r=f'"{name}"'))
        return name, pw

    yield make
    for name in created:
        admin.execute(f'DROP OWNED BY "{name}"')
        admin.execute(f'DROP ROLE "{name}"')
    admin.close()


def _problems(name, pw):
    with psycopg.connect(**_dsn(name, pw)) as conn, conn.cursor() as cur:
        return process_privilege_problems(cur)


def test_worker_like_login_member_of_app_only_is_clean(make_role):
    name, pw = make_role(["GRANT fin_app TO {r}"])
    assert _problems(name, pw) == []


def test_login_member_of_owner_is_reported(make_role):
    name, pw = make_role(["GRANT fin_owner TO {r}"])
    problems = _problems(name, pw)
    assert any("fin_owner" in p for p in problems), problems


@pytest.mark.parametrize("attr", ["CREATEROLE", "CREATEDB", "BYPASSRLS"])
def test_privileged_attributes_are_reported(make_role, attr):
    name, pw = make_role([f"ALTER ROLE {{r}} {attr}"])
    problems = _problems(name, pw)
    assert any(attr in p for p in problems), problems


def test_owning_objects_is_reported(make_role):
    name, pw = make_role(["GRANT CREATE ON SCHEMA public TO {r}"])
    with psycopg.connect(**_dsn(name, pw), autocommit=True) as conn:
        conn.execute(f"CREATE TABLE t_r93_owned_{uuid.uuid4().hex[:8]} (id int)")
    problems = _problems(name, pw)
    assert any("владеет объектами" in p for p in problems), problems

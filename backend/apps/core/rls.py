"""Row Level Security: второй контур изоляции поверх проверок приложения."""
from contextlib import contextmanager

from django.conf import settings
from django.db import connection, migrations, transaction

from .context import _as_uuid, company_context

POLICY = "company_isolation"
_COND = "company_id IS NOT DISTINCT FROM NULLIF(current_setting('app.company_id', true), '')::uuid"


def enable_rls_sql(table: str, column_expr: str | None = None) -> tuple[str, str]:
    cond = column_expr or _COND
    forward = f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS {POLICY} ON {table};
        CREATE POLICY {POLICY} ON {table} USING ({cond}) WITH CHECK ({cond});
    """
    reverse = f"""
        DROP POLICY IF EXISTS {POLICY} ON {table};
        ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
    """
    return forward, reverse


def enable_rls(table: str) -> migrations.RunSQL:
    """Использование в миграции модуля: operations = [..., rls.enable_rls("ledger_journal_entry")]."""
    return migrations.RunSQL(*enable_rls_sql(table))


def ceo_only_policy_sql(table: str, flag_column: str = "is_confidential") -> tuple[str, str]:
    """Ограничительная политика: строки с признаком конфиденциальности видит только роль CEO."""
    name = "confidential_ceo_only"
    cond = f"(NOT {flag_column}) OR current_setting('app.role', true) = 'CEO'"
    return (
        f"DROP POLICY IF EXISTS {name} ON {table}; "
        f"CREATE POLICY {name} ON {table} AS RESTRICTIVE USING ({cond}) WITH CHECK ({cond});",
        f"DROP POLICY IF EXISTS {name} ON {table};",
    )


def confidential_policy_sql(table: str, flag_column: str = "is_confidential") -> tuple[str, str]:
    """Синоним ceo_only_policy_sql: строки с is_confidential видит только CEO."""
    return ceo_only_policy_sql(table, flag_column)


# Служебный контекст (фоновые задачи без пользователя: загрузка курсов, первичная настройка).
# В запросах API не выставляется никогда: роль запроса берётся только из учётной записи.
SYSTEM_ROLE = "SYSTEM"


def ceo_write_policy_sql(table: str, events: tuple[str, ...] = ("INSERT",)) -> tuple[str, str]:
    """Второй слой для правила «записывает только CEO»: ограничительная политика на запись.

    Действует на роль приложения; владелец схемы (миграции, команды развёртывания) не ограничивается.
    Допускаются роли контекста CEO и служебная SYSTEM. Чтение политика не затрагивает.
    """
    cond = "current_setting(''app.role'', true) IN (''CEO'', ''SYSTEM'') OR current_user = %L"
    fwd, rev = [], []
    for ev in events:
        name = f"ceo_write_{ev.lower()}"
        clause = f"WITH CHECK ({cond})" if ev == "INSERT" else f"USING ({cond}) WITH CHECK ({cond})"
        if ev == "DELETE":
            clause = f"USING ({cond})"
        fwd.append(
            f"DO $$ BEGIN EXECUTE 'DROP POLICY IF EXISTS {name} ON {table}'; "
            f"EXECUTE format('CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR {ev} {clause}', "
            f"current_user{', current_user' if ev == 'UPDATE' else ''}); END $$;"
        )
        rev.append(f"DROP POLICY IF EXISTS {name} ON {table};")
    return "\n".join(fwd), "\n".join(rev)


def forbid_mutation_sql(table: str, events: str = "UPDATE OR DELETE") -> tuple[str, str]:
    """Неизменяемость на уровне БД (действует и для CEO, и для владельца таблицы)."""
    name = f"{table}_immutable"
    return (
        f"DROP TRIGGER IF EXISTS {name} ON {table}; "
        f"CREATE TRIGGER {name} BEFORE {events} ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION fin_forbid_mutation();",
        f"DROP TRIGGER IF EXISTS {name} ON {table};",
    )


TRUNCATE_FN = r"""
CREATE OR REPLACE FUNCTION fin_forbid_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Единственное исключение — очистка тестовой базы между тестами (имя базы test_* и явный флаг сеанса).
  IF current_database() LIKE 'test\_%' AND current_setting('fin.test_flush', true) = 'on' THEN
    RETURN NULL;
  END IF;
  RAISE EXCEPTION 'immutable_row: TRUNCATE on % is forbidden', TG_TABLE_NAME
    USING ERRCODE = 'restrict_violation';
END $$;
"""


def forbid_truncate_sql(table: str) -> tuple[str, str]:
    """Запрет TRUNCATE на уровне оператора (действует и для владельца таблицы, D-14).

    Вызывать в миграции модуля не обязательно: после каждой миграции grant_app_role ставит этот триггер
    на все таблицы с триггером `<таблица>_immutable` и на таблицы из register_no_delete().
    """
    name = f"{table}_no_truncate"
    return (
        f"DROP TRIGGER IF EXISTS {name} ON {table}; "
        f"CREATE TRIGGER {name} BEFORE TRUNCATE ON {table} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION fin_forbid_truncate();",
        f"DROP TRIGGER IF EXISTS {name} ON {table};",
    )


_NO_DELETE: set[str] = set()


def register_no_delete(*tables: str) -> None:
    """Таблицы, строки которых приложение никогда не удаляет (D-16): у роли приложения отзывается DELETE,
    а TRUNCATE запрещается всем. Вызывается из AppConfig.ready() модуля-владельца таблиц."""
    _NO_DELETE.update(tables)


def protect_tables(cur, role: str | None) -> None:
    """Отзыв DELETE у роли приложения и запрет TRUNCATE для журнальных и зарегистрированных таблиц."""
    cur.execute("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r'")
    existing = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT 1 FROM pg_proc WHERE proname = 'fin_forbid_truncate'")
    has_fn = cur.fetchone() is not None
    for table in sorted((set(append_only_tables(cur)) | _NO_DELETE) & existing):
        if role:
            cur.execute(f'REVOKE DELETE, TRUNCATE ON "{table}" FROM "{role}"')
        if has_fn:
            cur.execute(forbid_truncate_sql(table)[0])


def grant_app_role(sender=None, **kwargs):
    """После миграций выдаёт роли приложения права на таблицы.

    У журнальных таблиц (с триггером неизменяемости `<таблица>_immutable`) право DELETE отзывается:
    неизменяемость держат и триггер, и отсутствие привилегии. TRUNCATE роли не выдаётся вовсе.
    """
    from django.db import connections

    conn = connections[kwargs.get("using") or "default"]
    role = settings.DB_APP_ROLE
    if not role:
        return
    with conn.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = %s", [role])
        row = cur.fetchone()
        if not row or row[0]:
            return
        cur.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
        cur.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"')
        cur.execute(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"')
        cur.execute(f'REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM "{role}"')
        protect_tables(cur, role)
        for table, privs in expected_revocations(cur).items():
            cur.execute(f'REVOKE {", ".join(sorted(privs))} ON "{table}" FROM "{role}"')


# Единый декларативный список ограничений прав роли приложения сверх общей выдачи (D-49). Обработчик
# post_migrate выдаёт права на все таблицы, поэтому отзывы в отдельных миграциях им перекрывались бы:
# любое ограничение прав на таблицу записывается здесь. Тест test_app_role_privileges сверяет фактические
# права после полного migrate со списком для всех таблиц.
APP_TABLE_PRIVILEGE_LIMITS = {
    # Компании создаёт и изменяет только роль-владелец (команды развёртывания).
    "core_company": {"INSERT", "UPDATE", "DELETE"},
    # Справочник валют общий для всех компаний и строк RLS не имеет: приложение его только читает.
    "core_currency": {"INSERT", "UPDATE", "DELETE"},
    # D-48: сессии не удаляются — только завершаются.
    "identity_user_session": {"DELETE"},
    # D-48: реестр ключей завершённых сессий — только чтение и вставка.
    "identity_ended_session_key": {"UPDATE", "DELETE"},
    # D-51: реестр использованных резервных кодов — только чтение и вставка.
    "identity_used_recovery_code": {"UPDATE", "DELETE"},
    # R93-F2: служебные таблицы Django пишет только процесс миграций (post_migrate выполняется ролью-владельцем):
    # журнал миграций (подделка — пропуск миграций безопасности), реестр типов и права моделей. Приложение — SELECT.
    "django_migrations": {"INSERT", "UPDATE", "DELETE"},
    "django_content_type": {"INSERT", "UPDATE", "DELETE"},
    "auth_permission": {"INSERT", "UPDATE", "DELETE"},
}


def expected_revocations(cur) -> dict[str, set[str]]:
    """Какие из прав SELECT/INSERT/UPDATE/DELETE роли приложения отозваны на каждой таблице."""
    cur.execute("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r'")
    existing = {r[0] for r in cur.fetchall()}
    out: dict[str, set[str]] = {}
    for table in (set(append_only_tables(cur)) | _NO_DELETE) & existing:
        out.setdefault(table, set()).add("DELETE")
    # Полностью неизменяемые таблицы: у роли приложения нет и права UPDATE (D-04).
    for table in set(append_only_tables(cur, event_bit=16)) & existing:
        out.setdefault(table, set()).add("UPDATE")
    for table, privs in APP_TABLE_PRIVILEGE_LIMITS.items():
        if table in existing:
            out.setdefault(table, set()).update(privs)
    return out


def append_only_tables(cur, event_bit: int = 8) -> list[str]:
    """Таблицы с триггером `<таблица>_immutable` на событие: 8 — DELETE, 16 — UPDATE."""
    cur.execute(
        "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE NOT t.tgisinternal AND n.nspname = 'public' AND t.tgname = c.relname || '_immutable' "
        "AND (t.tgtype & %s) = %s",
        [event_bit, event_bit],
    )
    return [r[0] for r in cur.fetchall()]


# Условие политики company_isolation в том виде, в каком его хранит pg_policies (нормализованное PostgreSQL).
CANONICAL_COMPANY_FILTER = (
    "(NOT (company_id IS DISTINCT FROM (NULLIF(current_setting('app.company_id'::text, true), ''::text))::uuid))"
)


def db_role_problems(using: str = "default") -> list[str]:
    """Проверка перед запуском: под какой ролью соединено приложение и все ли таблицы компании под RLS."""
    from django.conf import settings
    from django.db import connections

    problems = []
    with connections[using].cursor() as cur:
        cur.execute("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        user, is_super, bypass = cur.fetchone()
        if is_super or bypass:
            problems.append(f"роль соединения {user}: SUPERUSER={is_super} BYPASSRLS={bypass} — RLS не действует")
        cur.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'company_id' AND NOT a.attisdropped "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"
        )
        problems += [f"таблица {r[0]}: RLS не включена полностью" for r in cur.fetchall()]
        # Изоляция по компании (D-45): у каждой таблицы с company_id должна быть разрешающая политика
        # канонической формы (её создают rls-миграции), а каждая разрешающая политика, действующая для роли
        # приложения (PUBLIC или любая роль, в которую она входит, с учётом членства), обязана иметь ровно
        # каноническое условие и в USING, и в WITH CHECK. Подстрока «app.company_id» не считается: условие
        # вида «... IS NOT NULL OR true» её содержит, но изоляции не даёт. PostgreSQL объединяет разрешающие
        # политики через OR, поэтому одна открытая политика открывает таблицу всем компаниям.
        company_tables = (
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public' "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'company_id' AND NOT a.attisdropped "
            "WHERE c.relkind = 'r'"
        )
        cur.execute(
            f"SELECT c.relname {company_tables} AND NOT EXISTS (SELECT 1 FROM pg_policies p "
            "WHERE p.schemaname = 'public' AND p.tablename = c.relname AND p.permissive = 'PERMISSIVE' "
            "AND p.cmd = 'ALL' AND p.qual = %s AND coalesce(p.with_check, p.qual) = %s) ORDER BY 1",
            [CANONICAL_COMPANY_FILTER, CANONICAL_COMPANY_FILTER],
        )
        problems += [f"таблица {r[0]}: нет политики изоляции по app.company_id" for r in cur.fetchall()]
        cur.execute(
            "SELECT p.tablename, p.policyname, p.cmd, p.qual, p.with_check FROM pg_policies p "
            f"WHERE p.schemaname = 'public' AND p.permissive = 'PERMISSIVE' AND p.tablename IN "
            f"(SELECT c.relname {company_tables}) "
            "AND EXISTS (SELECT 1 FROM unnest(p.roles) r WHERE r = 'public' OR pg_has_role(%s, r, 'MEMBER')) "
            "ORDER BY 1, 2",
            [settings.DB_APP_ROLE],
        )
        for table, pol, cmd, qual, check in cur.fetchall():
            using_ok = cmd == "INSERT" or qual == CANONICAL_COMPANY_FILTER
            check_ok = cmd in ("SELECT", "DELETE") or (check if check is not None else qual) == CANONICAL_COMPANY_FILTER
            if not (using_ok and check_ok):
                problems.append(f"таблица {table}: разрешающая политика {pol} ({cmd}) не ограничивает по "
                                "app.company_id в канонической форме")
        for table in ("core_company", "identity_totp_device", "identity_recovery_code", "identity_user_session",
                      "identity_login_attempt"):
            cur.execute("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = %s", [table])
            row = cur.fetchone()
            if not row or not row[0]:
                problems.append(f"таблица {table}: RLS не включена полностью")
    return problems


def set_db_context(company_id, user_id=None, role=None) -> None:
    """Меняет контекст внутри уже открытой транзакции запроса (например, после проверки пароля).

    Действует до конца транзакции; Python-контекст менеджеров обновляется вместе с контекстом БД.
    """
    from . import context as ctx_module

    company_id, user_id = _as_uuid(company_id), _as_uuid(user_id)
    with connection.cursor() as cur:
        _set(cur, company_id, user_id, role)
    ctx_module._ctx.set(ctx_module.RequestContext(company_id, user_id, role))


def _set(cur, company_id, user_id, role):
    cur.execute(
        "SELECT set_config('app.company_id', %s, true), set_config('app.user_id', %s, true), "
        "set_config('app.role', %s, true)",
        [str(company_id or ""), str(user_id or ""), role or ""],
    )


@contextmanager
def rls_context(company_id, user_id=None, role=None):
    """Транзакция с контекстом БД (SET LOCAL app.*) и ролью приложения; плюс Python-контекст.

    Все финансовые команды и запросы API выполняются внутри него.
    """
    company_id, user_id = _as_uuid(company_id), _as_uuid(user_id)
    app_role = settings.DB_APP_ROLE
    with transaction.atomic(), company_context(company_id, user_id, role):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT current_setting('app.company_id', true), current_setting('app.user_id', true), "
                "current_setting('app.role', true), current_user"
            )
            prev_company, prev_user, prev_role, prev_db_user = cur.fetchone()
            _set(cur, company_id, user_id, role)
            switch = bool(app_role) and prev_db_user != app_role
            if switch:
                cur.execute(f'SET LOCAL ROLE "{app_role}"')
        try:
            yield
        except BaseException:
            # Исключение откатывает транзакцию (или точку сохранения) — SET LOCAL отменяет сама БД.
            # Запросы здесь недопустимы: после ошибки SQL транзакция «сломана», и исходная ошибка потерялась бы.
            raise
        else:
            if not connection.needs_rollback:
                with connection.cursor() as cur:
                    if switch:
                        cur.execute("RESET ROLE")
                    _set(cur, prev_company, prev_user, prev_role)


# R-93 (вариант 4): учётная запись процесса приложения не должна давать прав владельца схемы.
PRIVILEGED_ROLES = ("fin_owner", "fin_migrate", "fin_maint", "pg_write_all_data")


def process_privilege_problems(cur) -> list[str]:
    """Проверка учётной записи соединения веб-процесса или Celery (session_user), а не только текущей роли.

    Отказ, если учётная запись — суперпользователь, обходит RLS, может создавать роли или базы, является
    членом роли владельца/миграций/обслуживания (тогда SET ROLE вернул бы права владельца) или владеет
    объектами схемы. Вызывается командой check_db_security в контейнерах web и worker.
    """
    problems = []
    cur.execute(
        "SELECT session_user, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
        "FROM pg_roles WHERE rolname = session_user"
    )
    user, is_super, bypass, createrole, createdb = cur.fetchone()
    for flag, name in ((is_super, "SUPERUSER"), (bypass, "BYPASSRLS"), (createrole, "CREATEROLE"),
                       (createdb, "CREATEDB")):
        if flag:
            problems.append(f"учётная запись процесса {user}: {name}")
    for role in PRIVILEGED_ROLES:
        cur.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", [role])
        if cur.fetchone()[0]:
            cur.execute("SELECT pg_has_role(session_user, %s, 'MEMBER')", [role])
            if cur.fetchone()[0]:
                problems.append(f"учётная запись процесса {user}: член роли {role} (права владельца через SET ROLE)")
    cur.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND pg_has_role(session_user, c.relowner, 'MEMBER')"
    )
    owned = cur.fetchone()[0]
    if owned:
        problems.append(f"учётная запись процесса {user}: владеет объектами схемы ({owned})")
    return problems

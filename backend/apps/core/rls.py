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


def forbid_mutation_sql(table: str, events: str = "UPDATE OR DELETE") -> tuple[str, str]:
    """Неизменяемость на уровне БД (действует и для CEO, и для владельца таблицы)."""
    name = f"{table}_immutable"
    return (
        f"DROP TRIGGER IF EXISTS {name} ON {table}; "
        f"CREATE TRIGGER {name} BEFORE {events} ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION fin_forbid_mutation();",
        f"DROP TRIGGER IF EXISTS {name} ON {table};",
    )


def grant_app_role(sender=None, **kwargs):
    """После миграций выдаёт роли приложения права на таблицы.

    У журнальных таблиц (с триггером неизменяемости `<таблица>_immutable`) право DELETE отзывается:
    неизменяемость держат и триггер, и отсутствие привилегии. TRUNCATE роли не выдаётся вовсе.
    """
    role = settings.DB_APP_ROLE or connection.settings_dict.get("USER")
    if not role:
        return
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = %s", [role])
        row = cur.fetchone()
        if not row or row[0]:
            return
        cur.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
        cur.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"')
        cur.execute(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"')
        cur.execute(f'REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM "{role}"')
        for table in append_only_tables(cur):
            cur.execute(f'REVOKE DELETE, TRUNCATE ON "{table}" FROM "{role}"')


def append_only_tables(cur) -> list[str]:
    cur.execute(
        "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE NOT t.tgisinternal AND n.nspname = 'public' AND t.tgname = c.relname || '_immutable' "
        "AND (t.tgtype & 8) = 8"  # триггер срабатывает на DELETE
    )
    return [r[0] for r in cur.fetchall()]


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

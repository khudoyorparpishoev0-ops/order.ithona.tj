"""Зонды регрессии D-42…D-52 после установки или обновления (STAGE 3 §10). Только изолированная база.

Запуск из backend/ текущей версии:
    python manage.py shell -c "exec(open('<путь>/probe.py').read())"
Каждый зонд — попытка нарушения защиты ролью приложения (SET ROLE fin_app с контекстом компании) внутри
транзакции, которая затем откатывается. Печатает PROBE <имя> OK|FAIL и итог UPGRADE_PROBES_OK / _FAILED.
Данные берутся из засева seed.py (кассир cashier-a@upgrade.example.test).
"""
import hashlib
import sys

from django.conf import settings
from django.db import connection, transaction

from apps.core.rls import db_role_problems, expected_revocations

APP = settings.DB_APP_ROLE or "fin_app"
results = []


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Rollback(Exception):
    pass


def probe(name, fn):
    ok, detail = False, ""
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                ok, detail = fn(cur)
            raise Rollback
    except Rollback:
        pass
    except Exception as exc:  # зонд сломался сам — это провал, не успех
        ok, detail = False, f"ошибка зонда: {exc}"
    results.append(ok)
    print(f"PROBE {name} {'OK' if ok else 'FAIL'} {detail}".rstrip())


def as_app(cur, role="CASHIER", user=None):
    cur.execute(f'SET LOCAL ROLE "{APP}"')
    cur.execute("SELECT set_config('app.company_id', %s, true), set_config('app.user_id', %s, true), "
                "set_config('app.role', %s, true)", [str(company), str(user or cashier), role])


def rejected(cur, sql, params=()):
    cur.execute("SAVEPOINT p")
    try:
        cur.execute(sql, params)
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT p")
        return True, str(exc).splitlines()[0][:90]
    cur.execute("RELEASE SAVEPOINT p")
    return False, f"принято, затронуто строк: {cur.rowcount}"


with connection.cursor() as cur:
    cur.execute("SELECT id, company_id FROM identity_user WHERE email = 'cashier-a@upgrade.example.test'")
    cashier, company = cur.fetchone()
    cur.execute("SELECT id FROM identity_user WHERE company_id = %s AND role = 'CEO'", [company])
    ceo = cur.fetchone()[0]


def d44_update_future(cur):
    as_app(cur)
    cur.execute("UPDATE identity_user_session SET last_seen_at = now() + interval '100 days' "
                "WHERE key_hash = %s RETURNING last_seen_at <= now() + interval '121 seconds'", [h("open-a")])
    row = cur.fetchone()
    return bool(row and row[0]), "last_seen_at обрезан" if row and row[0] else f"строка: {row}"


def d44_insert_future(cur):
    as_app(cur)
    cur.execute("INSERT INTO identity_user_session (id, key_hash, ip, user_agent, created_at, last_seen_at, "
                "mfa_passed_at, end_reason, user_id) VALUES (gen_random_uuid(), %s, '127.0.0.1', 'p', now(), "
                "now() + interval '9 days', now(), '', %s) RETURNING last_seen_at <= now() + interval '121 seconds'",
                [h("probe-new"), cashier])
    return bool(cur.fetchone()[0]), ""


def d46_revive(cur):
    as_app(cur)
    cur.execute("UPDATE identity_user_session SET ended_at = NULL, end_reason = '' WHERE key_hash = %s",
                [h("ended-a")])
    cur.execute("SELECT ended_at IS NOT NULL FROM identity_user_session WHERE key_hash = %s", [h("ended-a")])
    return bool(cur.fetchone()[0]), ""


def d48_delete_session(cur):
    as_app(cur)
    return rejected(cur, "DELETE FROM identity_user_session WHERE key_hash = %s", [h("ended-a")])


def d48_backfill_and_reuse(cur):
    cur.execute("SELECT count(*) FROM identity_ended_session_key WHERE key_hash = %s", [h("ended-a")])
    if cur.fetchone()[0] != 1:
        return False, "ключ ранее завершённой сессии не перенесён в реестр"
    as_app(cur)
    return rejected(cur, "INSERT INTO identity_user_session (id, key_hash, ip, user_agent, created_at, last_seen_at, "
                         "mfa_passed_at, end_reason, user_id) VALUES (gen_random_uuid(), %s, '127.0.0.1', 'p', "
                         "now(), now(), now(), '', %s)", [h("ended-a"), cashier])


def d48_registry_immutable(cur):
    as_app(cur)
    for sql in ("DELETE FROM identity_ended_session_key", "UPDATE identity_ended_session_key SET key_hash = 'x'",
                "DELETE FROM identity_used_recovery_code", "UPDATE identity_used_recovery_code SET code_hash = 'x'",
                "TRUNCATE identity_user_session"):
        ok, detail = rejected(cur, sql)
        if not ok:
            return False, f"{sql}: {detail}"
    return True, ""


def d49_privileges(cur):
    expected = expected_revocations(cur)
    cur.execute("SELECT c.relname, has_table_privilege(%s, c.oid, 'DELETE'), has_table_privilege(%s, c.oid, 'UPDATE'), "
                "has_table_privilege(%s, c.oid, 'INSERT'), has_table_privilege(%s, c.oid, 'TRUNCATE') "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' "
                "AND c.relkind = 'r'", [APP] * 4)
    bad = []
    for table, can_del, can_upd, can_ins, can_trunc in cur.fetchall():
        rev = expected.get(table, set())
        if can_trunc:
            bad.append(f"{table}: TRUNCATE")
        for priv, has in (("DELETE", can_del), ("UPDATE", can_upd), ("INSERT", can_ins)):
            if priv in rev and has:
                bad.append(f"{table}: {priv}")
    for table, priv in (("identity_user_session", "DELETE"), ("identity_ended_session_key", "DELETE"),
                        ("identity_ended_session_key", "UPDATE"), ("identity_used_recovery_code", "DELETE"),
                        ("identity_used_recovery_code", "UPDATE")):
        cur.execute("SELECT has_table_privilege(%s, %s, %s)", [APP, table, priv])
        if cur.fetchone()[0]:
            bad.append(f"{table}: {priv} (явный перечень)")
    return not bad, "; ".join(bad[:5])


def d45_db_security(cur):
    cur.execute(f'SET LOCAL ROLE "{APP}"')
    problems = db_role_problems("default")
    return not problems, "; ".join(problems[:3])


def d50_mfa(cur):
    as_app(cur)
    for sql, params in (
        ("UPDATE identity_recovery_code SET used_at = NULL WHERE code_hash = %s", [h("used-code-a")]),
        ("UPDATE identity_totp_device SET last_counter = 1 WHERE user_id = %s", [cashier]),
        ("UPDATE identity_totp_device SET secret_encrypted = 'swap' WHERE user_id = %s", [cashier]),
        ("DELETE FROM identity_totp_device WHERE user_id = %s", [cashier]),
    ):
        ok, detail = rejected(cur, sql, params)
        if not ok:
            return False, f"{sql.split(' WHERE')[0]}: {detail}"
    return True, ""


def d51_used_code(cur):
    cur.execute("SELECT count(*) FROM identity_used_recovery_code WHERE code_hash = %s", [h("used-code-a")])
    if cur.fetchone()[0] != 1:
        return False, "использованный до обновления код не перенесён в реестр"
    as_app(cur)
    cur.execute("SAVEPOINT q")
    cur.execute("DELETE FROM identity_recovery_code WHERE code_hash = %s", [h("used-code-a")])
    return rejected(cur, "INSERT INTO identity_recovery_code (id, code_hash, used_at, created_at, user_id) "
                         "VALUES (gen_random_uuid(), %s, NULL, now(), %s)", [h("used-code-a"), cashier])


def d52_context_spoof(cur):
    for role in ("SYSTEM", "CEO"):
        as_app(cur, role=role)
        ok, detail = rejected(cur, "DELETE FROM identity_totp_device WHERE user_id = %s", [cashier])
        if not ok:
            return False, f"app.role={role}: {detail}"
    return True, "подмена app.user_id на id директора — остаточный риск R-93, здесь не проверяется"


def isolation(cur):
    as_app(cur)
    cur.execute("SELECT count(*) FROM ledger_journal_entry WHERE company_id <> %s", [company])
    foreign = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM ledger_journal_entry")
    own = cur.fetchone()[0]
    return foreign == 0 and own > 0, f"своих проводок {own}, чужих видно {foreign}"


def ledger_balanced(cur):
    # По каждой компании под ролью приложения с контекстом её CEO: владелец схемы на STAGING не SUPERUSER,
    # и при FORCE RLS без контекста видит 0 строк — проверка «0 несбалансированных» была бы пустой.
    cur.execute("SELECT company_id, id FROM identity_user WHERE role = 'CEO' AND email LIKE '%%upgrade.example.test'")
    ceos = cur.fetchall()
    cur.execute(f'SET LOCAL ROLE "{APP}"')
    unbalanced = seeded = 0
    for comp, ceo_id in ceos:
        cur.execute("SELECT set_config('app.company_id', %s, true), set_config('app.user_id', %s, true), "
                    "set_config('app.role', 'CEO', true)", [str(comp), str(ceo_id)])
        cur.execute("SELECT count(*) FROM (SELECT entry_id FROM ledger_entry_line GROUP BY entry_id "
                    "HAVING sum(CASE WHEN side = 'DEBIT' THEN amount_base ELSE -amount_base END) <> 0) t")
        unbalanced += cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM ledger_journal_entry WHERE description LIKE 'UPGRADE-%%'")
        seeded += cur.fetchone()[0]
    return (len(ceos) == 2 and unbalanced == 0 and seeded == 10,
            f"компаний {len(ceos)}, проводок засева {seeded} (ожидалось 10), несбалансированных {unbalanced}")


for name, fn in (("D-44 update future", d44_update_future), ("D-44 insert future", d44_insert_future),
                 ("D-46 revive ended", d46_revive), ("D-48 delete session", d48_delete_session),
                 ("D-48 backfill+reuse key", d48_backfill_and_reuse), ("D-48 registries", d48_registry_immutable),
                 ("D-49 privileges", d49_privileges), ("D-45 db security", d45_db_security),
                 ("D-50 mfa", d50_mfa), ("D-51 used code", d51_used_code), ("D-52 context spoof", d52_context_spoof),
                 ("isolation", isolation), ("ledger", ledger_balanced)):
    probe(name, fn)
print("UPGRADE_PROBES_OK" if all(results) else f"UPGRADE_PROBES_FAILED {results.count(False)}")
if not all(results):
    sys.exit(1)
_ = ceo

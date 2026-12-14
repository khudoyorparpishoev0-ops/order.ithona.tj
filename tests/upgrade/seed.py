"""Засев синтетики для регрессии обновления (STAGE 3 §10). Только изолированная тестовая база.

Запуск из backend/ любой версии (старой или текущей):
    python manage.py shell -c "exec(open('<путь>/seed.py').read())"
Создаёт две вымышленные компании, директоров и кассира, сбалансированные проводки, открытую и завершённую
сессии, использованный и свежий резервные коды, подтверждённое TOTP-устройство кассира. Вставки идут
ролью-владельцем прямым SQL — так засев не зависит от API конкретной версии.
"""
import hashlib
import uuid
from decimal import Decimal

from apps.core.rls import rls_context
from apps.core.timeutils import business_today
from apps.identity.models import Role
from apps.ledger.services import Line, post_entry
from django.core.management import call_command
from django.db import connection


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


ids = {}
for tag, name in (("A", "ООО «Обновление А»"), ("B", "ООО «Обновление Б»")):
    call_command("bootstrap_company", name=name, ceo_email=f"ceo-{tag.lower()}@upgrade.example.test",
                 ceo_name=f"Директор {tag}")
    with connection.cursor() as cur:
        cur.execute("SELECT c.id, u.id FROM core_company c JOIN identity_user u ON u.company_id = c.id "
                    "WHERE c.name = %s AND u.role = %s", [name, Role.CEO])
        ids[tag] = cur.fetchone()

company, ceo = ids["A"]
with connection.cursor() as cur:
    cashier = uuid.uuid4()
    cur.execute("INSERT INTO identity_user (id, company_id, email, password, role, full_name, is_active, language, "
                "created_at, must_change_password) SELECT %s, company_id, 'cashier-a@upgrade.example.test', password, "
                "%s, 'Кассир А', true, language, now(), false FROM identity_user WHERE id = %s",
                [cashier, Role.CASHIER, ceo])
    for i, (key, ended) in enumerate((("open-a", False), ("ended-a", True))):
        cur.execute("INSERT INTO identity_user_session (id, key_hash, ip, user_agent, created_at, last_seen_at, "
                    "mfa_passed_at, ended_at, end_reason, user_id) VALUES (%s, %s, '127.0.0.1', 'upgrade', "
                    "now() - interval '1 hour', now() - interval '5 minutes', now() - interval '1 hour', "
                    "CASE WHEN %s THEN now() - interval '2 minutes' END, CASE WHEN %s THEN 'logout' ELSE '' END, %s)",
                    [uuid.uuid4(), h(key), ended, ended, cashier])
    for code, used in (("used-code-a", True), ("fresh-code-a", False)):
        cur.execute("INSERT INTO identity_recovery_code (id, code_hash, used_at, created_at, user_id) VALUES "
                    "(%s, %s, CASE WHEN %s THEN now() - interval '1 day' END, now() - interval '2 days', %s)",
                    [uuid.uuid4(), h(code), used, cashier])
    cur.execute("INSERT INTO identity_totp_device (id, secret_encrypted, confirmed_at, last_counter, created_at, "
                "user_id) VALUES (%s, 'synthetic-secret', now() - interval '2 days', 1000, now(), %s)",
                [uuid.uuid4(), cashier])

today = business_today()
for tag, (comp, actor) in ids.items():
    for i in range(5):
        amount = Decimal(100 + i) + Decimal("0.25")
        with rls_context(comp, actor, Role.CEO):
            post_entry(company_id=comp, actor_id=actor, operation_type="EXPENSE_RECOGNIZE", entry_date=today,
                       lines=[Line("6010", "DEBIT", amount, expense_category_id=uuid.uuid4()),
                              Line("2010", "CREDIT", amount, counterparty_id=uuid.uuid4())],
                       idempotency_key=f"upgrade-{tag}-{i}", description=f"UPGRADE-{tag}-{i}")
print(f"UPGRADE_SEED_OK company_a={company} company_b={ids['B'][0]} cashier={cashier}")

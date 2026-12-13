"""Учения PITR: вымышленные сбалансированные проводки одной партией (только демо-кластер, не production).

Запуск (из backend/; вызывает infra/backup/pitr_drill.sh):
    PITR_BATCH=A PITR_COUNT=50 python manage.py shell -c "exec(open('../infra/backup/pitr_seed.py').read())"
Первая партия создаёт вымышленную компанию «ООО «Учения PITR»» и её директора. Каждая проводка помечена
описанием «PITR-<партия>-<номер>», чтобы после восстановления проверить, какие партии на месте.
"""
import os
import uuid
from decimal import Decimal

from apps.core.models import Company
from apps.core.rls import rls_context
from apps.core.timeutils import business_today
from apps.identity.models import Role, User
from apps.ledger.services import Line, post_entry
from django.db import connection

NAME = "ООО «Учения PITR»"
batch, count = os.environ["PITR_BATCH"], int(os.environ.get("PITR_COUNT", "50"))

with connection.cursor() as cur:  # владелец БД видит компанию без контекста (FORCE RLS действует на fin_app)
    cur.execute("SELECT id FROM core_company WHERE name = %s", [NAME])
    row = cur.fetchone()
if row is None:
    from django.core.management import call_command
    call_command("bootstrap_company", name=NAME, ceo_email="ceo@pitr.example.test", ceo_name="Директор учений")
    with connection.cursor() as cur:
        cur.execute("SELECT id FROM core_company WHERE name = %s", [NAME])
        row = cur.fetchone()
company_id = row[0]
with connection.cursor() as cur:
    cur.execute("SELECT id FROM identity_user WHERE company_id = %s AND role = %s", [company_id, Role.CEO])
    ceo_id = cur.fetchone()[0]

today = business_today()
for i in range(count):
    amount = Decimal(100 + i) + Decimal("0.25")
    with rls_context(company_id, ceo_id, Role.CEO):
        post_entry(company_id=company_id, actor_id=ceo_id, operation_type="EXPENSE_RECOGNIZE", entry_date=today,
                   lines=[Line("6010", "DEBIT", amount, expense_category_id=uuid.uuid4()),
                          Line("2010", "CREDIT", amount, counterparty_id=uuid.uuid4())],
                   idempotency_key=f"pitr-{batch}-{i}", description=f"PITR-{batch}-{i}")
print(f"PITR_SEED_OK batch={batch} count={count} company={company_id}")
_ = (Company, User)  # импорт моделей нужен для загрузки приложений в shell -c

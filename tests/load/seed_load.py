"""Синтетика для нагрузочных сценариев (STAGE 3 §24). Только отдельная тестовая база (fin_load_*).

Запуск из backend/:
    LOAD_COMPANIES=10 LOAD_OUT=/путь/accounts.json \
        python manage.py shell -c "exec(open('../tests/load/seed_load.py').read())"
Создаёт LOAD_COMPANIES вымышленных компаний; в каждой — директор, кассир, бухгалтер и два заявителя с
привязанным вторым фактором (секрет известен только этому файлу учётных записей), счета с остатками,
поставщик, категория. Пишет JSON с учётными записями для locustfile.py. Пароли и секреты — синтетические,
файл не коммитится.
"""
import json
import os
import secrets
import sys

import pyotp
from django.db import connection
from django.utils import timezone

from apps.core.models import Company, CompanySettings
from apps.expenses.services import seed_defaults
from apps.identity import crypto
from apps.identity.models import Role, TOTPDevice, User

sys.path.insert(0, os.path.abspath("../tests/security"))
from world import build_treasury_world, build_world  # noqa: E402

assert connection.settings_dict["NAME"].startswith("fin_load_"), "засев только в отдельную базу fin_load_*"
roles = [Role.CEO, Role.CASHIER, Role.ACCOUNTANT, Role.REQUESTER, Role.REQUESTER]
out = {"companies": []}
for n in range(int(os.environ.get("LOAD_COMPANIES", "10"))):
    company = Company.objects.create(name=f"ООО «Нагрузка {n + 1}»")
    CompanySettings.unscoped.get_or_create(company=company)
    seed_defaults(company.pk)
    users, accounts = {}, []
    for i, role in enumerate(roles):
        email, password = f"load-{n + 1}-{role.lower()}-{i}@load.example.test", "Load-" + secrets.token_urlsafe(12)
        user = User.objects.create_user(email, password, company=company, role=role, full_name=f"Нагрузка {role} {i}")
        secret = pyotp.random_base32()
        TOTPDevice.objects.create(user=user, secret_encrypted=crypto.encrypt(secret), confirmed_at=timezone.now(),
                                  last_counter=0)
        users.setdefault(role, user)
        accounts.append({"role": role, "email": email, "password": password, "secret": secret})
    world = build_treasury_world(company, users, with_transfers=False)
    world.update(build_world(company, users[Role.CEO]))
    from apps.core.context import company_context
    from apps.expenses import services as ex
    with company_context(company.pk, user_id=users[Role.CEO].pk, role="CEO"):
        world["category"] = ex.create_category({"code": "LOAD_ADM", "name": "Канцелярия (нагрузка)",
                                                "kind": "ADMINISTRATIVE"})
    out["companies"].append({
        "id": str(company.pk), "accounts": accounts, "office": str(world["office"].pk),
        "category": str(world["category"].pk), "supplier": str(world["supplier"].pk),
    })
with open(os.environ["LOAD_OUT"], "w") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(f"LOAD_SEED_OK companies={len(out['companies'])} accounts={sum(len(c['accounts']) for c in out['companies'])}")

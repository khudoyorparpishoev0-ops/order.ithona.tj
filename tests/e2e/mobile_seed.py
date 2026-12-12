# Наполнение базы для мобильного e2e AGENT-05 (данные вымышленные). Запуск: manage.py shell < mobile_seed.py
import json
import os
from types import SimpleNamespace

from django.utils import timezone

from apps.core.models import Company, CompanySettings
from apps.counterparties.models import Supplier
from apps.expenses.models import ExpenseCategory
from apps.expenses.services import seed_defaults
from apps.identity.crypto import encrypt
from apps.identity.models import Role, TOTPDevice, User
from apps.requests.tests.conftest import approved_request
from apps.treasury.tests.conftest import fund, make_accounts

SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # учебный секрет только для этой временной базы
PW = os.environ["E2E_PASSWORD"]
company = Company.objects.create(name="ООО «Мобильный QA»")
CompanySettings.unscoped.get_or_create(company=company)
seed_defaults(company.pk)
users = {}
for role, email in (("CEO", "m-ceo"), ("CASHIER", "m-cash"), ("ACCOUNTANT", "m-acc"), ("REQUESTER", "m-req"),
                    ("CHIEF_ENGINEER", "m-eng")):
    u = User.objects.create_user(f"{email}@example.test", PW, company=company, role=getattr(Role, role),
                                 full_name=f"QA {role}")
    TOTPDevice.objects.create(user=u, secret_encrypted=encrypt(SECRET), confirmed_at=timezone.now())
    users[role] = u
acc = make_accounts(company, users)
fund(users["CEO"], acc.office, "5000.00")
fund(users["CEO"], acc.onhand, "777123.45")
fund(users["CEO"], acc.home, "888234.56")
supplier = Supplier.unscoped.create(company=company, name="ООО «Мобильный поставщик»")
cat = {c.code: c for c in ExpenseCategory.unscoped.filter(company=company)}
env = SimpleNamespace(company=company, cat=cat, supplier=supplier, project=None, ceo=users["CEO"],
                      accountant=users["ACCOUNTANT"])
req = approved_request(env, users["ACCOUNTANT"], amount="300.00", category="STATIONERY", project=False,
                       purpose="QA мобильная оплата")
print("SEED", json.dumps({"request": str(req.pk), "secret": SECRET}))

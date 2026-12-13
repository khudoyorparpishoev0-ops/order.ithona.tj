# Наполнение базы для независимого e2e проектов и бюджетов AGENT-05 (данные вымышленные).
# Запуск: manage.py shell < projects_seed.py
import json
import os

from django.utils import timezone

from apps.core.models import Company, CompanySettings
from apps.counterparties.models import Customer, Supplier
from apps.expenses.models import ExpenseCategory
from apps.expenses.services import seed_defaults
from apps.identity.crypto import encrypt
from apps.identity.models import Role, TOTPDevice, User
from apps.treasury.tests.conftest import fund, make_accounts

SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # учебный секрет только для этой временной базы
PW = os.environ["E2E_PASSWORD"]
company = Company.objects.create(name="ООО «Проектный QA»")
CompanySettings.unscoped.get_or_create(company=company)
seed_defaults(company.pk)
users = {}
for role, email in (("CEO", "p-ceo"), ("CASHIER", "p-cash"), ("ACCOUNTANT", "p-acc"), ("REQUESTER", "p-req"),
                    ("CHIEF_ENGINEER", "p-eng")):
    u = User.objects.create_user(f"{email}@example.test", PW, company=company, role=getattr(Role, role),
                                 full_name=f"QA {role}")
    TOTPDevice.objects.create(user=u, secret_encrypted=encrypt(SECRET), confirmed_at=timezone.now())
    users[role] = u
acc = make_accounts(company, users)
fund(users["CEO"], acc.office, "5000.00")
Customer.unscoped.create(company=company, name="ООО «QA Заказчик»")
supplier = Supplier.unscoped.create(company=company, name="ООО «QA Поставщик»")
cat = ExpenseCategory.unscoped.filter(company=company, kind="PROJECT", budget_item="MATERIALS").first()
assert cat, "нет категории проекта со статьёй MATERIALS"
print("SEED", json.dumps({"secret": SECRET, "category": str(cat.pk), "supplier": str(supplier.pk)}))

"""Синтетическая демонстрационная компания для DEVELOPMENT и STAGING (STAGE 3, §21).

Все лица, названия, суммы и файлы вымышлены. Реальных данных компании здесь нет и быть не должно.
Финансовые операции проходят только через сервисы модулей (проводки — через ledger.post_entry внутри них),
справочники (проекты, заказчики, поставщики, договоры, бюджет) — моделями, как в первичной настройке.

Идемпотентность: компания ищется по названию; если она уже засеяна — ничего не меняется. Ключи идемпотентности
операций детерминированы (`seed-demo:<компания>:<шаг>`), поэтому повтор после сбоя на середине не создаёт дублей:
сервисы возвращают уже проведённые операции.
"""
import os
import secrets
from decimal import Decimal as D

from django.db import transaction

DEMO_COMPANY = "ООО «Демо-Альфа» (синтетические данные)"
DEMO_OTHER_COMPANY = "ООО «Демо-Бета» (синтетические данные, проверка изоляции)"
ALLOWED_ENVS = {"development", "staging"}  # белый список (F-SD1)

# Вымышленные сотрудники: роль → (ключ, ФИО)
STAFF = [
    ("CEO", "ceo", "Директоров Алишер (демо)"),
    ("ACCOUNTANT", "accountant", "Счётова Мадина (демо)"),
    ("CASHIER", "cashier", "Кассиров Фаррух (демо)"),
    ("CHIEF_ENGINEER", "engineer", "Инженеров Бахтиёр (демо)"),
    ("REQUESTER", "requester1", "Заявкин Рустам (демо)"),
    ("REQUESTER", "requester2", "Заявкина Нигина (демо)"),
]
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class SeedRefused(Exception):
    pass


def current_env() -> str:
    return (os.environ.get("FIN_ENV") or "").strip().lower()


def check_env():
    """Только явный FIN_ENV=development|staging; при DEBUG=False — только staging. Иначе отказ."""
    from django.conf import settings

    env = current_env()
    if env not in ALLOWED_ENVS:
        raise SeedRefused(f"FIN_ENV={env or '<не задан>'}: разрешено только development или staging; "
                          "синтетические данные в PRODUCTION не загружаются")
    if not settings.DEBUG and env != "staging":
        raise SeedRefused(f"FIN_ENV={env} при DEBUG=False: разрешён только staging")
    return env


def _email(prefix, key):
    return f"demo-{prefix}-{key}@example.test"


def _make_company(name):
    from apps.core.models import Company, CompanySettings

    company = Company.objects.filter(name=name).first()
    if company is None:
        company = Company.objects.create(name=name)
    CompanySettings.unscoped.get_or_create(company=company)
    return company


def _make_users(company, prefix, staff):
    from apps.identity.models import User

    users, passwords = {}, {}
    for role, key, name in staff:
        email = _email(prefix, key)
        user = User.objects.filter(email=email).first()
        if user is None:
            password = secrets.token_urlsafe(18)
            user = User.objects.create_user(email, password, company=company, role=role, full_name=name,
                                            must_change_password=True)
            passwords[email] = password
        users[key] = user
    return users, passwords


def seed(stdout=None) -> dict:
    """Засевает обе компании. Возвращает сводку; временные пароли — только в сводке (один раз)."""
    check_env()
    from apps.identity.models import Role

    with transaction.atomic():
        main = _make_company(DEMO_COMPANY)
        other = _make_company(DEMO_OTHER_COMPANY)
        users, passwords = _make_users(main, "alfa", STAFF)
        other_users, other_passwords = _make_users(other, "beta", [(Role.CEO, "ceo", "Бетов Шерзод (демо)"),
                                                                     (Role.ACCOUNTANT, "accountant",
                                                                      "Бетова Зарина (демо)")])
        _seed_main(main, users)
        _seed_other(other, other_users)
    return {"companies": [str(main.pk), str(other.pk)], "passwords": passwords | other_passwords}


def _k(company, step):
    return f"seed-demo:{company.pk}:{step}"


def _ctx(user):
    from apps.core.context import company_context

    return company_context(user.company_id, user.pk, user.role)


def _accounts(company, ceo, cashier, accountant):
    from apps.treasury import services as treasury
    from apps.treasury.models import MoneyAccount

    def mk(kind, name, currency="TJS", responsible=None):
        found = MoneyAccount.unscoped.filter(company=company, kind=kind, name=name).first()
        if found:
            return found
        return treasury.create_money_account(company_id=company.pk, actor_id=ceo.pk, kind=kind, name=name,
                                             currency=currency,
                                             responsible_user_id=responsible.pk if responsible else None)

    with _ctx(ceo):
        return {
            "onhand": mk("CEO_ON_HAND", "Деньги у директора (демо)"),       # 1005
            "home": mk("HOME_CASH", "Домашняя касса (демо)"),               # 1010
            "office": mk("OFFICE_CASH", "Офисная касса (демо)", responsible=cashier),  # 1020
            "bank": mk("BANK", "Банк «Демо» (демо)", responsible=accountant),          # 1030
            "adv": mk("ACCOUNTABLE", "Подотчёт бухгалтера (демо)", responsible=accountant),  # 1100
        }


def _opening(company, ceo, accounts):
    from apps.core.timeutils import business_today
    from apps.treasury import services as treasury

    with _ctx(ceo):
        for name, amount in (("home", "30000.00"), ("office", "50000.00"), ("bank", "80000.00")):
            treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk,
                                         money_account_id=accounts[name].pk, amount=D(amount),
                                         entry_date=business_today(), idempotency_key=_k(company, f"open:{name}"))


def _seed_main(company, u):
    from apps.counterparties.models import Customer, Supplier
    from apps.expenses.models import ExpenseCategory
    from apps.expenses.services import seed_defaults
    from apps.projects.models import Contract, Project
    from apps.receivables import services as receivables

    ceo, accountant, cashier = u["ceo"], u["accountant"], u["cashier"]
    with _ctx(ceo):
        seed_defaults(company.pk)
    acc = _accounts(company, ceo, cashier, accountant)
    _opening(company, ceo, acc)

    customer, _ = Customer.unscoped.get_or_create(company=company, name="ООО «Заказчик-Демо»")
    supplier, _ = Supplier.unscoped.get_or_create(company=company, name="ООО «Поставщик-Демо»")
    Supplier.unscoped.get_or_create(company=company, name="ИП «Материалы-Демо»")
    project, _ = Project.unscoped.get_or_create(company=company, code="PRJ-DEMO-1",
                                                defaults={"name": "Объект «Демо-1»", "status": "ACTIVE",
                                                          "customer": customer})
    Project.unscoped.get_or_create(company=company, code="PRJ-DEMO-2",
                                   defaults={"name": "Объект «Демо-2» (план)", "status": "PLANNED",
                                             "customer": customer})
    contract, _ = Contract.unscoped.get_or_create(company=company, project=project, number="Д-ДЕМО-1",
                                                  defaults={"amount": D("200000.00")})
    # Бюджет — через сервисы проектов (CEO, аудит budget.created / утверждения), идемпотентно (F-SD2)
    from apps.projects import services as project_services
    with _ctx(ceo):
        lines = [{"budget_item": item, "amount": D(amount)} for item, amount in
                 {"MATERIALS": "60000.00", "EQUIPMENT": "30000.00", "LABOR": "20000.00",
                  "TRANSPORT": "5000.00"}.items()]
        budget, _ = project_services.create_budget(project, lines, warn_threshold_pct=80,
                                                   idempotency_key=_k(company, "budget-1"))
        project_services.approve_budget(budget.pk)
    cat = {c.code: c for c in ExpenseCategory.unscoped.filter(company=company)}

    # Поступление заказчика (аванс) — наличными директору (1005), затем приёмка части работ (выручка 4010)
    with _ctx(ceo):
        receivables.register_receipt({"contract_id": contract.pk, "kind": "ADVANCE", "amount": D("40000.00"),
                                      "money_account_id": acc["onhand"].pk}, _k(company, "receipt:advance"))
        receivables.accept_work({"contract_id": contract.pk, "amount": D("60000.00")}, _k(company, "accept:1"))
    _requests(company, u, acc, project, supplier, cat)


def _requests(company, u, acc, project, supplier, cat):
    from apps.accountable import services as accountable
    from apps.core.timeutils import business_today
    from apps.documents import services as documents
    from apps.requests import services as req_services
    from apps.requests.models import PaymentRequest

    ceo, accountant, cashier, requester = u["ceo"], u["accountant"], u["cashier"], u["requester1"]
    req_services.ensure_document_access()
    today = business_today()

    def create(user, step, amount, purpose, category="MATERIALS"):
        with _ctx(user):
            req, _ = req_services.create_request({"purpose": purpose, "expense_category_id": cat[category].pk,
                                                  "requested_amount": D(amount), "supplier_id": supplier.pk,
                                                  "project_id": project.pk, "budget_item": category},
                                                 _k(company, f"req:{step}"))
        return req

    def submit_approve(req, submitter, approve=True):
        req = PaymentRequest.unscoped.get(pk=req.pk)
        if req.approval_status in ("DRAFT", "RETURNED"):
            with _ctx(submitter):
                req_services.submit(req.pk)
        req = PaymentRequest.unscoped.get(pk=req.pk)
        if approve and req.approval_status == "SUBMITTED":
            with _ctx(ceo):
                req_services.approve(req.pk)
        return PaymentRequest.unscoped.get(pk=req.pk)

    def document(user, req, step, amount):
        with _ctx(user):
            stored = documents.upload(user, name=f"накладная-{step}.pdf",
                                      content=PDF + f"seed-demo:{company.pk}:{step}".encode()).file
            alloc, _ = req_services.register_document(
                req.pk, {"doc_type": "WAYBILL", "number": f"Н-ДЕМО-{step}", "document_date": today,
                         "amount": D(amount), "received_on": today, "file_ids": [stored.pk]},
                _k(company, f"doc:{step}"))
        return alloc

    # 1. Заявка бухгалтера: утверждена, оплачена частично из кассы, документ проверен (расход признан)
    r1 = submit_approve(create(accountant, "1", "20000.00", "Цемент для объекта (демо)"), accountant)
    with _ctx(cashier):
        req_services.pay(r1.pk, money_account_id=acc["office"].pk, amount=D("12000.00"),
                         idempotency_key=_k(company, "pay:1"))
    a1 = document(accountant, r1, "1", "12000.00")
    with _ctx(accountant):  # повтор с тем же результатом возвращает уже проверенный документ
        req_services.verify_document(r1.pk, a1.pk, result="VERIFIED")

    # 2. Заявка заявителя: отправлена, ждёт решения директора
    submit_approve(create(requester, "2", "3500.00", "Транспорт до объекта (демо)", "TRANSPORT"), requester,
                   approve=False)

    # 3. Заявка бухгалтера: утверждена, деньги выданы под отчёт бухгалтеру (через деньги в пути)
    r3 = submit_approve(create(accountant, "3", "8000.00", "Мелкие закупки (демо)"), accountant)
    with _ctx(cashier):
        issue = accountable.issue(r3.pk, from_account_id=acc["office"].pk, amount=D("5000.00"),
                                  idempotency_key=_k(company, "issue:3"))
    if issue.status in ("SENT", "AWAITING_CONFIRMATION"):
        with _ctx(accountant):
            accountable.confirm_issue(issue.pk, _k(company, "issue:3:confirm"))

    # 4. Закупка в долг: утверждена, документ проверен без оплаты (кредиторка 2010)
    r4 = submit_approve(create(accountant, "4", "15000.00", "Оборудование в долг (демо)", "EQUIPMENT"), accountant)
    a4 = document(accountant, r4, "4", "15000.00")
    with _ctx(accountant):
        req_services.verify_document(r4.pk, a4.pk, result="VERIFIED")


def _seed_other(company, u):
    from apps.expenses.services import seed_defaults
    from apps.treasury import services as treasury
    from apps.treasury.models import MoneyAccount

    ceo = u["ceo"]
    with _ctx(ceo):
        seed_defaults(company.pk)
        office = MoneyAccount.unscoped.filter(company=company, kind="OFFICE_CASH").first() or \
            treasury.create_money_account(company_id=company.pk, actor_id=ceo.pk, kind="OFFICE_CASH",
                                          name="Касса «Бета» (демо)", currency="TJS")
    from apps.core.timeutils import business_today
    with _ctx(ceo):
        treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=office.pk,
                                     amount=D("7777.00"), entry_date=business_today(),
                                     idempotency_key=_k(company, "open:office"))

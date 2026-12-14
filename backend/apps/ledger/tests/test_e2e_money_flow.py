"""STAGE 3 §22: сквозной финансовый сценарий на сервисах (данные вымышленные).

Поступление заказчика → 1005 → 1010 → 1020 (через 1040) → заявка → утверждение → резерв → оплата → документ →
проверка → признание расхода → закрытие заявки. Проверяются: точный состав проводок, остатки, резерв, бюджет,
журнал аудита и видимость конфиденциальных счетов. Внутренние передачи — не расход, оплата — не признание."""
import uuid
from collections import Counter
from decimal import Decimal as D

import pytest
from django.db.models import Q, Sum

from apps.audit.models import AuditEvent
from apps.core.api_errors import DomainError
from apps.counterparties.models import Customer, Supplier
from apps.expenses.models import ExpenseCategory
from apps.expenses.services import seed_defaults
from apps.ledger.models import EntryLine, JournalEntry
from apps.projects.models import Budget, BudgetLine, Contract, Project
from apps.receivables import services as receivables
from apps.requests import services as requests
from apps.requests.tests.conftest import _documents_storage, add_doc, upload_file  # noqa: F401
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury
from apps.treasury.models import Reservation
from apps.treasury.tests.conftest import as_user, bal, make_accounts
from conftest import TEST_TODAY

pytestmark = pytest.mark.django_db


def key():
    return f"k-{uuid.uuid4()}"


def saldo(company, code, **flt):
    rows = EntryLine.unscoped.filter(company=company, account_code=code, **flt)
    agg = rows.aggregate(d=Sum("amount_base", filter=Q(side="DEBIT")), c=Sum("amount_base", filter=Q(side="CREDIT")))
    return (agg["d"] or D("0")) - (agg["c"] or D("0"))


@pytest.fixture
def world(company, users):
    seed_defaults(company.pk)
    acc = make_accounts(company, users)
    customer = Customer.unscoped.create(company=company, name="ООО «Сквозной заказчик»")
    project = Project.unscoped.create(company=company, code="PRJ-E2E", name="Объект «Сквозной»", status="ACTIVE",
                                      customer=customer)
    contract = Contract.unscoped.create(company=company, project=project, number="Д-E2E", amount=D("100000.00"))
    budget = Budget.unscoped.create(company=company, project=project, version=1, status="APPROVED",
                                    warn_threshold_pct=80)
    BudgetLine.unscoped.create(company=company, budget=budget, budget_item="MATERIALS", amount=D("10000.00"))
    supplier = Supplier.unscoped.create(company=company, name="ООО «Сквозная поставка»")
    cat = ExpenseCategory.unscoped.get(company=company, code="MATERIALS")
    return type("W", (), {"company": company, "users": users, "acc": acc, "project": project,
                          "contract": contract, "supplier": supplier, "cat": cat, "ceo": users["CEO"],
                          "cashier": users["CASHIER"], "accountant": users["ACCOUNTANT"],
                          "requester": users["REQUESTER"]})


def test_full_money_flow_customer_to_closed_request(world):
    w, c = world, world.company
    ceo, cashier, requester, accountant = w.ceo, w.cashier, w.requester, w.accountant

    # 1. Поступление заказчика наличными директору: аванс, не доход (Дт 1005 / Кт 2020)
    with as_user(ceo):
        receivables.register_receipt({"contract_id": w.contract.pk, "kind": "ADVANCE", "amount": D("5000.00"),
                                      "money_account_id": w.acc.onhand.pk}, key())
        # 2. 1005 → 1010 одним действием директора, без 1040
        treasury.instant_transfer(company_id=c.pk, actor_id=ceo.pk, from_account_id=w.acc.onhand.pk,
                                  to_account_id=w.acc.home.pk, amount=D("4000.00"), purpose="В домашнюю кассу",
                                  idempotency_key=key())
        # 3. 1010 → 1020 через 1040: отправляет директор, подтверждает кассир
        t = treasury.create_transfer(company_id=c.pk, actor_id=ceo.pk, from_account_id=w.acc.home.pk,
                                     to_account_id=w.acc.office.pk, amount=D("3000.00"), purpose="В офис",
                                     idempotency_key=key())
        treasury.send_transfer(company_id=c.pk, actor_id=ceo.pk, transfer_id=t.pk, idempotency_key=key())
    assert saldo(c, "1040") == D("3000.00")  # деньги в пути учтены один раз
    with as_user(cashier):
        treasury.confirm_transfer(company_id=c.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                  received_amount=D("3000.00"), idempotency_key=key())
    assert (bal(w.acc.onhand), bal(w.acc.home), bal(w.acc.office), saldo(c, "1040")) == (
        D("1000.00"), D("1000.00"), D("3000.00"), D("0.00"))
    assert not EntryLine.unscoped.filter(company=c, account_code__regex=r"^[56]").exists()  # переводы — не расход

    # 4. Заявка → утверждение → резерв
    with as_user(requester):
        req, _ = requests.create_request({"purpose": "Кабель для объекта", "expense_category_id": w.cat.pk,
                                          "requested_amount": D("1200.00"), "supplier_id": w.supplier.pk,
                                          "project_id": w.project.pk}, key())
        requests.submit(req.pk)
    with as_user(ceo):
        req, _ = requests.approve(req.pk)
    res = Reservation.unscoped.get(company=c, payment_request_id=req.pk, status="ACTIVE")
    assert (res.amount, res.funding_mode) == (D("1200.00"), "FUNDED")

    # 5. Оплата кассиром: не признание расхода (Дт 1210 / Кт 1020), резерв погашен
    with as_user(cashier):
        _, req, _ = requests.pay(req.pk, money_account_id=w.acc.office.pk, amount=D("1200.00"),
                                 idempotency_key=key())
    assert (saldo(c, "1210"), saldo(c, "5010")) == (D("1200.00"), D("0"))
    res.refresh_from_db()
    assert res.amount == D("0.00")  # резерв погашен оплатой (свободные средства не задвоены)

    # 6. Документ → проверка → признание расхода (Дт 5010 / Кт 2010) и зачёт аванса поставщику (Дт 2010 / Кт 1210)
    alloc = add_doc(w, requester, req, "1200.00")
    with as_user(accountant):  # бухгалтер не назначен ответственным — заявки не видит (селектор заявок)
        with pytest.raises(DomainError):
            requests.verify_document(req.pk, alloc.pk, result="VERIFIED")
    with as_user(ceo):
        requests.verify_document(req.pk, alloc.pk, result="VERIFIED")
    assert (saldo(c, "5010", project_id=w.project.pk, budget_item="MATERIALS"), saldo(c, "1210"),
            saldo(c, "2010")) == (D("1200.00"), D("0"), D("0"))

    # Чек об оплате (платёжный документ матрицы MATERIALS) не подтверждает получение и второй раз расход не признаёт
    pay_doc = add_doc(w, requester, req, "1200.00", doc_type="CASH_RECEIPT", confirms_receipt=False)
    with as_user(ceo):
        requests.verify_document(req.pk, pay_doc.pk, result="VERIFIED")
    assert saldo(c, "5010") == D("1200.00")

    # 7. Закрытие заявки директором (лимит самостоятельного закрытия бухгалтером = 0, №7)
    with as_user(ceo):
        requests.close(req.pk)
    req.refresh_from_db()
    assert (req.is_closed, req.payment_status, req.document_status) == (True, "PAID", "VERIFIED")
    res.refresh_from_db()
    assert res.status == "RELEASED"  # закрытие освобождает резерв

    # Книга: точный состав проводок, каждая сбалансирована; итоговые остатки
    ops = Counter(JournalEntry.unscoped.filter(company=c).values_list("operation_type", flat=True))
    assert sum(ops.values()) == 7, ops
    for e in JournalEntry.unscoped.filter(company=c):
        lines = EntryLine.unscoped.filter(entry=e)
        assert lines.count() >= 2
        assert (sum(x.amount_base for x in lines if x.side == "DEBIT")
                == sum(x.amount_base for x in lines if x.side == "CREDIT"))
    money = sum(saldo(c, code) for code in ("1005", "1010", "1020", "1030", "1040"))
    assert money == D("3800.00")  # 5000 поступило − 1200 оплачено
    assert (saldo(c, "2020"), saldo(c, "4010")) == (D("-5000.00"), D("0"))  # аванс — обязательство, не выручка
    assert saldo(c, "5010") + saldo(c, "6010") == D("1200.00")  # расход признан один раз, по документу
    assert (bal(w.acc.office), saldo(c, "1100")) == (D("1800.00"), D("0"))  # подотчёт не затронут

    # Аудит: ключевые шаги записаны
    actions = set(AuditEvent.objects.filter(company=c).values_list("action", flat=True))
    assert {"request.approved", "request.paid", "request.closed", "ledger.entry_posted"} <= actions, actions

    # Права: конфиденциальные счета 1005/1010 и их проводки кассиру и заявителю не видны
    for user in (cashier, requester):
        with as_user(user):
            visible = {a.pk for a in treasury_selectors.visible_accounts(c.pk, user.pk)}
        assert w.acc.onhand.pk not in visible and w.acc.home.pk not in visible
    assert TEST_TODAY  # сценарий шёл по управляемым бизнес-часам (D-34)

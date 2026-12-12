"""Кредиторка поставщикам: закупка в долг (T-26), частичное и полное погашение (T-27), карточка поставщика,
сроки и просрочка, видимость по ролям. Данные вымышленные."""
import datetime as dt

import pytest

from apps.counterparties.models import Supplier
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import JournalEntry
from apps.payables import selectors
from apps.requests.models import PaymentRequest
from apps.requests.tests.conftest import TODAY, D, add_doc, approved_request, as_user, bal, pay, verify
from conftest import client_for, make_user

pytestmark = pytest.mark.django_db
EXPENSE_CODES = ("5010", "5020", "6010", "6020", "1500")


def book(env, code, **analytics):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, code, **analytics).amount_base


def expenses(env):
    return sum((book(env, code) for code in EXPENSE_CODES), D("0.00"))


def card(env, user=None, today=None):
    with as_user(user or env.ceo):
        return selectors.supplier_card(env.supplier.pk, today=today)


def total(c, currency="TJS"):
    return next(t for t in c["totals"] if t["currency"] == currency)


def test_t26_purchase_on_credit_then_t27_partial_and_full_repayment(env):
    office_before, bank_before = bal(env.acc.office), bal(env.acc.bank)
    Supplier.unscoped.filter(pk=env.supplier.pk).update(payment_terms_days=10)
    req = approved_request(env, amount="20000.00")
    doc = add_doc(env, env.accountant, req, "20000.00")
    # Документ зарегистрирован, но не проверен: расхода и долга ещё нет (решение №37).
    assert expenses(env) == D("0.00") and book(env, "2010") == D("0.00")
    assert card(env)["invoices"] == []
    verify(env, env.ceo, req, doc)

    # T-26: Дт расход / Кт 2010; деньги не двигались; займы не затронуты; расход признан один раз.
    assert expenses(env) == D("20000.00")
    assert book(env, "2010", counterparty_id=env.supplier.pk) == D("20000.00")
    assert bal(env.acc.office) == office_before and bal(env.acc.bank) == bank_before
    assert book(env, "2040") == D("0.00") and book(env, "2050") == D("0.00")
    c = card(env)
    t = total(c)
    assert (t["invoiced"], t["paid"], t["advances"], t["debt"]) == (D("20000.00"), D("0.00"), D("0.00"), D("20000.00"))
    inv = c["invoices"][0]
    assert inv["unpaid"] == D("20000.00") and inv["due_on"] == TODAY + dt.timedelta(days=10)
    assert not inv["overdue"] and t["overdue"] == D("0.00") and t["debt_not_due"] == D("20000.00")
    assert c["ledger_check"]["matches"] and c["projects"] == [{"id": env.project.pk, "name": env.project.name}]

    # T-27: частичное погашение — Дт 1210 / Кт касса и сразу зачёт Дт 2010 / Кт 1210; расходы не растут.
    payment, _, _ = pay(env, env.cashier, req, "8000.00")
    assert expenses(env) == D("20000.00")
    assert book(env, "2010", counterparty_id=env.supplier.pk) == D("12000.00")
    assert book(env, "1210", counterparty_id=env.supplier.pk) == D("0.00")
    assert bal(env.acc.office) == office_before - D("8000.00")
    offsets = JournalEntry.unscoped.filter(company=env.company, operation_type="SUP_OFFSET")
    assert offsets.count() == 1
    c = card(env)
    t = total(c)
    assert (t["paid"], t["debt"], t["advances"]) == (D("8000.00"), D("12000.00"), D("0.00"))
    assert c["invoices"][0]["paid"] == D("8000.00") and c["invoices"][0]["unpaid"] == D("12000.00")
    assert [p["amount"] for p in c["payments"]] == [D("8000.00")] and c["ledger_check"]["matches"]

    # окончательное погашение
    pay(env, env.cashier, req, "12000.00")
    assert book(env, "2010", counterparty_id=env.supplier.pk) == D("0.00") and expenses(env) == D("20000.00")
    c = card(env)
    assert total(c)["debt"] == D("0.00") and c["invoices"][0]["unpaid"] == D("0.00")
    assert c["ledger_check"]["matches"] and not c["invoices"][0]["overdue"]
    assert PaymentRequest.unscoped.get(pk=req.pk).payment_status == "PAID"


def test_overdue_uses_request_due_date_then_supplier_terms_else_undefined(env):
    first = approved_request(env, amount="5000.00", due_date=TODAY + dt.timedelta(days=3))
    second = approved_request(env, amount="7000.00")
    for req, amount in ((first, "5000.00"), (second, "7000.00")):
        verify(env, env.ceo, req, add_doc(env, env.accountant, req, amount))
    c = card(env)
    t = total(c)
    # срок первой — из заявки; у второй срока нет и отсрочка поставщика не задана — «срок не определён»
    assert t["debt"] == D("12000.00") and t["overdue"] == D("0.00")
    assert t["debt_not_due"] == D("5000.00") and t["debt_due_date_undefined"] == D("7000.00")
    later = TODAY + dt.timedelta(days=10)
    c = card(env, today=later)
    t = total(c)
    assert t["overdue"] == D("5000.00") and t["debt_due_date_undefined"] == D("7000.00")
    assert c["oldest_overdue_due_date"] == TODAY + dt.timedelta(days=3) and c["days_overdue"] == 7
    # частичная оплата просроченной накладной уменьшает просрочку
    pay(env, env.cashier, first, "2000.00")
    assert total(card(env, today=later))["overdue"] == D("3000.00")
    with as_user(env.ceo):
        late = selectors.summary(overdue=True, today=later)
        assert [i["supplier_id"] for i in late] == [env.supplier.pk]
        assert selectors.summary(overdue=True) == []
        assert len(selectors.invoices(overdue=True, today=later)) == 1


def test_advance_is_not_debt_and_invoice_settles_it(env):
    """Предоплата — аванс 1210, а не расход и не долг; проверенная накладная зачитывает аванс."""
    req = approved_request(env, amount="10000.00")
    pay(env, env.cashier, req, "6000.00")
    c = card(env)
    t = total(c)
    assert (t["advances"], t["debt"], t["invoiced"]) == (D("6000.00"), D("0.00"), D("0.00"))
    assert c["advances"] == [{"request_id": req.pk, "request_number": req.number, "currency": "TJS",
                              "amount": D("6000.00")}]
    verify(env, env.ceo, req, add_doc(env, env.accountant, req, "10000.00"))
    c = card(env)
    t = total(c)
    assert (t["advances"], t["debt"], t["invoiced"]) == (D("0.00"), D("4000.00"), D("10000.00"))
    assert c["invoices"][0]["paid"] == D("6000.00") and c["ledger_check"]["matches"]


def test_visibility_by_role(env, api_client_for):
    mine = approved_request(env, env.accountant, amount="3000.00")
    verify(env, env.ceo, mine, add_doc(env, env.accountant, mine, "3000.00"))
    other = approved_request(env, env.requester, amount="4000.00")
    verify(env, env.ceo, other, add_doc(env, env.requester, other, "4000.00"))

    ceo = api_client_for("CEO")
    full = ceo.get(f"/api/v1/payables/suppliers/{env.supplier.pk}")
    assert full.status_code == 200
    body = full.json()
    assert body["scope"] == "all" and body["totals"][0]["debt"] == "7000.00" and body["ledger_check"]["matches"]
    assert isinstance(body["totals"][0]["debt"], str) and len(body["invoices"]) == 2
    listing = ceo.get("/api/v1/payables").json()["results"]
    assert listing[0]["supplier_name"] == env.supplier.name and listing[0]["totals"][0]["debt"] == "7000.00"
    assert len(ceo.get(f"/api/v1/payables/invoices?supplier_id={env.supplier.pk}").json()["results"]) == 2

    # бухгалтер видит расчёты только по своим заявкам и не получает сверку с книгой
    accountant = api_client_for("ACCOUNTANT")
    part = accountant.get(f"/api/v1/payables/suppliers/{env.supplier.pk}").json()
    assert part["scope"] == "own_requests" and part["totals"][0]["debt"] == "3000.00"
    assert "ledger_check" not in part and len(part["invoices"]) == 1

    # остальным ролям раздел не существует; ответ неотличим от несуществующего адреса
    missing = ceo.get("/api/v1/payables/suppliers/00000000-0000-7000-8000-000000000000")
    assert missing.status_code == 404
    for role in ("CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        client = api_client_for(role)
        for url in ("/api/v1/payables", "/api/v1/payables/invoices", f"/api/v1/payables/suppliers/{env.supplier.pk}"):
            assert client.get(url).status_code == 404


def test_other_company_sees_nothing(env, other_company):
    req = approved_request(env, amount="3000.00")
    verify(env, env.ceo, req, add_doc(env, env.accountant, req, "3000.00"))
    stranger = client_for(make_user(other_company, "CEO"))
    assert stranger.get(f"/api/v1/payables/suppliers/{env.supplier.pk}").status_code == 404
    assert stranger.get("/api/v1/payables").json()["results"] == []

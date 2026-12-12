"""Подотчёт: выдача через 1040, оплата из подотчёта, возврат поставщика → обязательная сдача кассиру (T-04, T-08).
Данные вымышленные."""
import uuid

import pytest

from apps.accountable import selectors, services
from apps.accountable.models import AccountableIssue
from apps.core.api_errors import DomainError
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import JournalEntry
from apps.requests import services as request_services
from apps.requests.models import PaymentRequest
from apps.requests.tests.conftest import D, approved_request, as_user, bal, key, pay
from apps.treasury.models import Reservation

pytestmark = pytest.mark.django_db


def reserve(req):
    return Reservation.unscoped.get(payment_request_id=req.pk, status="ACTIVE").amount


def issue(env, req, amount, user=None, **kw):
    with as_user(user or env.cashier):
        return services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D(amount), idempotency_key=key(), **kw)


def confirm(env, row, user=None, amount=None):
    with as_user(user or env.accountant):
        return services.confirm_issue(row.pk, key(), amount)


def test_issue_through_transit_confirm_pay_return(env):
    req = approved_request(env, amount="30000.00")  # ответственный — бухгалтер
    row = issue(env, req, "22000.00")
    assert row.status == "SENT" and row.employee_id == env.accountant.pk
    assert bal(env.acc.office) == D("78000.00")
    assert reserve(req) == D("8000.00")  # деньги покинули фонд — резерв уменьшен при выдаче
    with as_user(env.ceo):
        assert ledger_selectors.account_balance(env.company.pk, "1040").amount_base == D("22000.00")
        assert ledger_selectors.account_balance(env.company.pk, "5010").amount_base == D("0.00")  # выдача — не расход
    with as_user(env.cashier), pytest.raises(DomainError) as e:
        services.confirm_issue(row.pk, key())  # подтверждает только получатель
    assert e.value.status_code == 404
    row = confirm(env, row)
    account = row.money_account_id
    assert row.status == "RECEIVED" and row.received_amount == D("22000.00")
    assert selectors.in_hand(req.pk, account) == D("22000.00")
    adv = type("A", (), {"pk": account})
    payment, req, _ = pay(env, env.accountant, req, "18000.00", account=adv)
    assert payment.entry.operation_type == "PAY_ACCOUNTABLE" and payment.source_kind == "ACCOUNTABLE"
    assert reserve(req) == D("8000.00")  # оплата из подотчёта резерв повторно не уменьшает
    assert selectors.in_hand(req.pk, account) == D("4000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.accountant, req, "4000.01", account=adv)
    assert e.value.code == "accountable_funds_unavailable"
    with as_user(env.ceo):
        assert "unreturned_accountable_funds" in request_services.close_check(req.pk)["blockers"]
    with as_user(env.accountant):
        with pytest.raises(DomainError) as e:
            services.return_funds(req.pk, amount=D("4000.01"), idempotency_key=key())
        assert e.value.code == "exceeds_accountable_balance"
        back = services.return_funds(req.pk, amount=D("4000.00"), idempotency_key=key())
    assert back.status == "SENT" and selectors.in_hand(req.pk, account) == D("0.00")
    with as_user(env.accountant), pytest.raises(DomainError):
        services.confirm_return(back.pk, key())  # возврат подтверждает кассир
    with as_user(env.cashier):
        back = services.confirm_return(back.pk, key())
    assert back.status == "RECEIVED" and bal(env.acc.office) == D("82000.00")
    assert reserve(req) == D("12000.00")  # возврат в кассу восстанавливает резерв
    ops = set(JournalEntry.unscoped.filter(company=env.company).values_list("operation_type", flat=True))
    assert {"ADV_ISSUE_SEND", "ADV_ISSUE_RECEIVE", "PAY_ACCOUNTABLE", "ADV_RETURN_SEND", "ADV_RETURN_RECEIVE"} <= ops
    with as_user(env.ceo):
        assert ledger_selectors.account_balance(env.company.pk, "1040").amount_base == D("0.00")
        assert "unreturned_accountable_funds" not in request_services.close_check(req.pk)["blockers"]


def test_t08_supplier_refund_to_accountable_must_go_back_to_cash(env):
    req = approved_request(env, amount="10000.00")
    row = confirm(env, issue(env, req, "10000.00"))
    adv = type("A", (), {"pk": row.money_account_id})
    pay(env, env.accountant, req, "10000.00", account=adv)
    with as_user(env.accountant):
        refund, req = request_services.refund(req.pk, money_account_id=adv.pk, amount=D("3000.00"),
                                              idempotency_key=key())
    assert refund.entry.operation_type == "SUP_REFUND_ACC" and refund.must_return_to_cash
    assert selectors.must_return(req.pk, adv.pk) == D("3000.00") and selectors.in_hand(req.pk, adv.pk) == D("3000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.accountant, req, "3000.00", account=adv, confirm_not_duplicate=True, comment="повтор")
    assert e.value.code == "accountable_funds_unavailable"  # возврат нельзя направить на оплату
    other = approved_request(env, amount="3000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.accountant, other, "3000.00", account=adv)
    assert e.value.code == "accountable_funds_unavailable"  # и на другую закупку тоже
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            request_services.cancel(req.pk)
        assert e.value.code == "unreturned_funds"
    with as_user(env.accountant):
        back = services.return_funds(req.pk, amount=D("3000.00"), idempotency_key=key())
    with as_user(env.cashier):
        services.confirm_return(back.pk, key())
    assert selectors.must_return(req.pk, adv.pk) == D("0.00") and bal(env.acc.office) == D("93000.00")
    with as_user(env.accountant):
        card = selectors.employee_card(env.accountant.pk)
    assert card == [{"currency": "TJS", "received": D("10000.00"), "paid": D("10000.00"),
                     "supplier_refunds": D("3000.00"), "returned": D("3000.00"), "balance": D("0.00"),
                     "must_return_to_cash": D("0.00"), "overdue": D("0.00")}]


def test_issue_limits_rights_and_idempotency(env):
    req = approved_request(env, amount="10000.00")
    for user in (env.accountant, env.requester, env.engineer):
        with pytest.raises(DomainError) as e:
            issue(env, req, "100.00", user=user)
        assert e.value.status_code == 404
    with pytest.raises(DomainError) as e:
        issue(env, req, "10000.01")
    assert e.value.code == "exceeds_approved_amount"
    pay(env, env.cashier, req, "4000.00")
    with pytest.raises(DomainError) as e:
        issue(env, req, "6000.01")  # уже оплачено напрямую 4 000
    assert e.value.code == "exceeds_approved_amount"
    k = key()
    with as_user(env.cashier):
        first = services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D("6000.00"), idempotency_key=k)
        again = services.issue(req.pk, from_account_id=env.acc.office.pk, amount=D("6000.00"), idempotency_key=k)
    assert first.pk == again.pk and AccountableIssue.unscoped.count() == 1 and bal(env.acc.office) == D("90000.00")
    with pytest.raises(DomainError):
        issue(env, req, "0.01")
    draft = PaymentRequest.unscoped.get(pk=approved_request(env, amount="100.00").pk)
    with as_user(env.ceo):
        request_services.cancel(draft.pk)
    with pytest.raises(DomainError):
        issue(env, draft, "50.00")  # только по утверждённой открытой заявке


def test_partial_receipt_is_discrepancy_and_blocks_close(env):
    req = approved_request(env, amount="5000.00")
    row = confirm(env, issue(env, req, "5000.00"), amount="4900.00")
    assert row.status == "DISCREPANCY" and row.received_amount == D("4900.00")
    assert selectors.in_hand(req.pk, row.money_account_id) == D("4900.00")
    assert selectors.close_blockers(req) == ["unreturned_accountable_funds"]
    with as_user(env.ceo):
        assert ledger_selectors.account_balance(env.company.pk, "1040").amount_base == D("100.00")  # ждёт решения


def test_visibility_employee_sees_only_own(env, api_client_for):
    req = approved_request(env, amount="5000.00")
    row = confirm(env, issue(env, req, "5000.00"))
    accountant, requester, ceo, cashier = (api_client_for(r) for r in ("ACCOUNTANT", "REQUESTER", "CEO", "CASHIER"))
    assert accountant.get(f"/api/v1/accountable/employees/{env.accountant.pk}").status_code == 200
    assert requester.get(f"/api/v1/accountable/employees/{env.accountant.pk}").status_code == 404
    assert requester.get(f"/api/v1/accountable/employees/{uuid.uuid4()}").status_code == 404
    assert requester.get("/api/v1/accountable/issues").json()["results"] == []
    assert [r["id"] for r in cashier.get("/api/v1/accountable/issues").json()["results"]] == [str(row.pk)]
    balances = ceo.get("/api/v1/accountable/balances").json()["results"]
    assert balances[0]["currencies"][0]["balance"] == "5000.00"
    own = requester.get("/api/v1/accountable/balances").json()["results"]
    assert own == [{"employee_id": str(env.requester.pk), "currencies": []}]
    denied = accountant.post("/api/v1/accountable/issues", {"payment_request_id": str(req.pk),
                                                           "from_account_id": str(env.acc.office.pk), "amount": "1.00"},
                             format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert denied.status_code == 404
    back = accountant.post("/api/v1/accountable/returns", {"payment_request_id": str(req.pk), "amount": "5000.00"},
                           format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert back.status_code == 201 and back.json()["status"] == "SENT"
    done = cashier.post(f"/api/v1/accountable/returns/{back.json()['id']}/confirm-receipt", {}, format="json",
                        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert done.status_code == 200 and done.json()["status"] == "RECEIVED"


def test_status_follows_transfer_confirmed_directly_in_treasury(env):
    """Сотрудник подтвердил передачу через API казначейства, минуя маршруты подотчёта: статус не устаревает."""
    from apps.treasury import services as treasury

    req = approved_request(env, amount="5000.00")
    row = issue(env, req, "5000.00")
    assert row.status == "SENT"
    with as_user(env.accountant):
        treasury.confirm_transfer(company_id=env.company.pk, actor_id=env.accountant.pk, transfer_id=row.transfer_id,
                                  received_amount=D("5000.00"), idempotency_key=key())
    # слушатель передач обновил строку в транзакции казначейства — без какого-либо чтения подотчёта
    from apps.accountable.models import AccountableIssue
    assert AccountableIssue.unscoped.get(pk=row.pk).status == "RECEIVED"
    with as_user(env.accountant):
        assert selectors.visible_issues().get(pk=row.pk).status == "RECEIVED"
        assert selectors.available_for_payment(req, row.money_account_id) == D("5000.00")
    payment, _, _ = pay(env, env.accountant, req, "5000.00", account=type("A", (), {"pk": row.money_account_id}))
    assert payment.amount == D("5000.00")


def test_reversed_payment_from_accountable_returns_money_to_employee_balance(env):
    """Сторно оплаты из подотчёта по утверждённой корректировке: деньги снова числятся за сотрудником
    и подлежат отчёту или сдаче кассиру; резерв повторно не уменьшается."""
    from apps.adjustments.testing import approved_adjustment

    req = approved_request(env, amount="5000.00")
    row = confirm(env, issue(env, req, "5000.00"))
    account = type("A", (), {"pk": row.money_account_id})
    payment, req, _ = pay(env, env.accountant, req, "5000.00", account=account)
    assert selectors.in_hand(req.pk, account.pk) == D("0.00")
    with as_user(env.ceo):
        adj = approved_adjustment(env.company, env.ceo, target_id=payment.entry_id)
        _, req = request_services.reverse_operation(req.pk, kind="PAYMENT", operation_id=payment.pk,
                                                    adjustment_id=adj, reason="Оплата не состоялась")
        assert "unreturned_accountable_funds" in request_services.close_blockers(req)
    assert req.payment_status == "UNPAID"
    assert selectors.in_hand(req.pk, account.pk) == D("5000.00")
    assert selectors.available_for_payment(req, account.pk) == D("5000.00")
    assert not Reservation.unscoped.filter(payment_request_id=req.pk, status="ACTIVE", amount__gt=0).exists()
    with as_user(env.accountant):
        back = services.return_funds(req.pk, amount=D("5000.00"), idempotency_key=key())
    with as_user(env.cashier):
        services.confirm_return(back.pk, key())
    assert reserve(req) == D("5000.00") and bal(env.acc.office) == D("100000.00")


def test_payment_from_accountable_corrected_through_adjustments_api(env, api_client_for):
    """Оплата из подотчёта исправляется тем же путём, что и оплата из кассы: сотрудник запрашивает корректировку
    своей оплаты, директор утверждает — сторно в книге и пересчёт заявки одной транзакцией."""
    from apps.adjustments.models import AdjustmentRequest

    ceo, accountant = api_client_for("CEO"), api_client_for("ACCOUNTANT")
    req = approved_request(env, amount="5000.00")
    row = confirm(env, issue(env, req, "5000.00"))
    account = type("A", (), {"pk": row.money_account_id})
    payment, req, _ = pay(env, env.accountant, req, "3000.00", account=account)
    assert JournalEntry.unscoped.get(pk=payment.entry_id).source_type == "payment_request"
    asked = accountant.post(f"/api/v1/payment-requests/{req.pk}/corrections",
                            {"kind": "PAYMENT", "operation_id": str(payment.pk), "reason": "Оплата не состоялась"},
                            format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert asked.status_code == 201, asked.content
    assert PaymentRequest.unscoped.get(pk=req.pk).paid_total == D("3000.00")  # до утверждения ничего не меняется
    done = ceo.post(f"/api/v1/adjustments/{asked.json()['adjustment_id']}/approve", {"comment": "ок"},
                    format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert done.status_code == 200 and done.json()["status"] == "POSTED", done.content
    now = PaymentRequest.unscoped.get(pk=req.pk)
    assert now.paid_total == D("0.00") and now.payment_status == "UNPAID"
    assert selectors.in_hand(req.pk, account.pk) == D("5000.00")
    assert JournalEntry.unscoped.get(pk=payment.entry_id).status == "REVERSED"
    assert AdjustmentRequest.unscoped.get(pk=asked.json()["adjustment_id"]).status == "POSTED"


def test_employee_cannot_learn_confidential_account_ids_from_accountable_rows(env):
    """D-17 для подотчёта: источник выдачи — только офисная касса; ни в одной строке выдачи или возврата,
    видимой сотруднику на уровне БД, нет id счёта 1005/1010, и сдать подотчёт на такой счёт нельзя."""
    from django.db import connection

    from apps.core.rls import rls_context

    req = approved_request(env, amount="5000.00")
    for hidden in (env.acc.home, env.acc.onhand):
        with as_user(env.ceo), pytest.raises(DomainError) as exc:
            services.issue(req.pk, from_account_id=hidden.pk, amount=D("1000.00"), idempotency_key=key())
        assert exc.value.code == "invalid_source"
    row = confirm(env, issue(env, req, "5000.00"))
    # сотрудник пытается сдать подотчёт на счёт директора (id он знать не должен, но и угадав — отказ без подробностей)
    for hidden in (env.acc.home, env.acc.onhand):
        with as_user(env.accountant), pytest.raises(DomainError) as exc:
            services.return_funds(req.pk, amount=D("100.00"), idempotency_key=key(), to_account_id=hidden.pk)
        assert getattr(exc.value, "status_code", None) == 404
    with as_user(env.accountant):
        services.return_funds(req.pk, amount=D("1000.00"), idempotency_key=key())
    secret = {str(env.acc.home.pk), str(env.acc.onhand.pk), str(env.acc.home_usd.pk)}
    with rls_context(env.company.pk, env.accountant.pk, "ACCOUNTANT"), connection.cursor() as cur:
        cur.execute("SELECT from_account_id::text, money_account_id::text FROM accountable_issue")
        seen = {v for r in cur.fetchall() for v in r}
        cur.execute("SELECT to_account_id::text, money_account_id::text FROM accountable_return")
        seen |= {v for r in cur.fetchall() for v in r}
    assert seen and not (seen & secret)
    assert str(row.from_account_id) == str(env.acc.office.pk)

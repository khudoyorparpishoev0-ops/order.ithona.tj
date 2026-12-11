"""Заявки: жизненный цикл, оплаты (Дт 1210), документы, признание расхода после проверки (№37), закрытие.
Сценарии TEST_PLAN: T-05, T-06, T-07, T-09, T-10, T-11, T-16, T-28, T-29. Данные вымышленные."""
import datetime as dt

import pytest

from apps.core.api_errors import DomainError
from apps.core.models import CompanySettings
from apps.ledger import selectors as ledger_selectors
from apps.ledger import services as ledger
from apps.ledger.models import EntryLine, JournalEntry
from apps.projects import services as project_services
from apps.projects.models import BudgetOverrunApproval
from apps.requests import selectors, services
from apps.requests.models import ApprovalEvent, ExpenseRecognition, Payment, PaymentRequest
from apps.treasury.models import Reservation

from .conftest import (
    PDF,
    TODAY,
    D,
    add_doc,
    approved_request,
    as_user,
    bal,
    key,
    make_request,
    pay,
    upload_file,
    verify,
)

pytestmark = pytest.mark.django_db


def code(excinfo):
    return excinfo.value.code


def reserve(req):
    return Reservation.unscoped.get(payment_request_id=req.pk, status="ACTIVE").amount


def ledger_balance(env, account, req):
    with as_user(env.ceo):
        return ledger_selectors.account_balance(env.company.pk, account, payment_request_id=req.pk).amount_base


def assert_books_balanced(company):
    for entry in JournalEntry.unscoped.filter(company=company):
        lines = EntryLine.unscoped.filter(entry=entry)
        debit = sum((ln.amount_base for ln in lines if ln.side == "DEBIT"), D("0"))
        credit = sum((ln.amount_base for ln in lines if ln.side == "CREDIT"), D("0"))
        assert debit == credit, entry.operation_type


def assert_identity(req):
    """Тождество API §8.1: признано = оплачено − сальдо 1210 + сальдо 2010."""
    assert req.recognized_total == req.paid_net - req.prepaid + req.payable


def refresh(req):
    return PaymentRequest.unscoped.get(pk=req.pk)


# ---------------------------------------------------------------- жизненный цикл

def test_lifecycle_submit_return_approve_reserves_by_currency_fund(env):
    req = make_request(env, env.requester)
    assert (req.approval_status, req.payment_status, req.document_status) == ("DRAFT", "UNPAID", "NONE")
    with as_user(env.requester):
        services.submit(req.pk)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.return_for_rework(req.pk, " ")
        assert code(e) == "reason_required"
        services.return_for_rework(req.pk, "Уточните количество")
    with as_user(env.requester):
        services.update_request(req.pk, {"requested_amount": D("28000.00")})
        services.submit(req.pk)
    with as_user(env.ceo):
        req, warnings = services.approve(req.pk, approved_amount=D("25000.00"))
    assert req.approval_status == "APPROVED" and req.approved_amount == D("25000.00")
    assert req.funding_mode == "FUNDED" and reserve(req) == D("25000.00") and warnings == []
    assert bal(env.acc.office) == D("100000.00")  # резерв не меняет денежный остаток
    actions = list(ApprovalEvent.unscoped.filter(request=req).values_list("action", flat=True))
    assert actions == ["CREATED", "SUBMITTED", "RETURNED", "SUBMITTED", "APPROVED"]
    with as_user(env.ceo):
        assert services.approve(req.pk)[0].approved_amount == D("25000.00")  # повтор команды ничего не меняет
    assert Reservation.unscoped.filter(payment_request_id=req.pk).count() == 1


@pytest.mark.parametrize("role", ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_only_ceo_approves_rejects_returns(env, role):
    req = make_request(env, env.users[role])
    with as_user(env.users[role]):
        services.submit(req.pk)
        for command in (services.approve, lambda pk: services.reject(pk, "нет"),
                        lambda pk: services.return_for_rework(pk, "нет"),
                        lambda pk: services.approve_additional(pk, new_amount=D("1"), comment="x")):
            with pytest.raises(DomainError) as e:
                command(req.pk)
            assert e.value.status_code == 404
    assert refresh(req).approval_status == "SUBMITTED"


def test_reject_and_cancel_release_reservation(env):
    req = make_request(env, env.requester)
    with as_user(env.requester):
        services.submit(req.pk)
    with as_user(env.ceo):
        assert services.reject(req.pk, "Не требуется").approval_status == "REJECTED"
    req2 = approved_request(env)
    assert reserve(req2) == D("30000.00")
    with as_user(env.accountant), pytest.raises(DomainError):
        services.cancel(req2.pk)  # после утверждения отменяет только директор
    with as_user(env.ceo):
        assert services.cancel(req2.pk, "Закупка отменена").approval_status == "CANCELLED"
    row = Reservation.unscoped.get(payment_request_id=req2.pk)
    assert (row.status, row.amount) == ("RELEASED", D("0.00"))  # T-29
    draft = make_request(env, env.requester)
    with as_user(env.requester):
        assert services.cancel(draft.pk).approval_status == "CANCELLED"  # инициатор — до утверждения


def test_unfunded_approval_is_not_shown_as_funded(env):
    req = make_request(env, env.accountant, amount="200000.00", project=False, category="RENT")
    with as_user(env.accountant):
        services.submit(req.pk)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.approve(req.pk)
        assert code(e) == "insufficient_free_funds" and e.value.details is None  # суммы фонда не раскрываются
        req, warnings = services.approve(req.pk, allow_unfunded=True)
    assert req.funding_mode == "FUTURE_FUNDING" and "free_funds_insufficient_future_funding" in warnings
    assert Reservation.unscoped.get(payment_request_id=req.pk).funding_mode == "FUTURE_FUNDING"


def test_edit_only_own_draft(env):
    req = make_request(env, env.requester)
    with as_user(env.engineer), pytest.raises(DomainError) as e:
        services.update_request(req.pk, {"purpose": "x"})
    assert e.value.status_code == 404  # чужая заявка не существует
    with as_user(env.requester):
        services.submit(req.pk)
        with pytest.raises(DomainError) as e:
            services.update_request(req.pk, {"purpose": "x"})
        assert code(e) == "not_editable"


# ---------------------------------------------------------------- оплаты

def test_t05_payment_only_for_approved_and_debits_1210_not_expense(env):
    draft = make_request(env, env.accountant)
    with pytest.raises(DomainError) as e:
        pay(env, env.ceo, draft, "100.00")
    assert code(e) == "request_not_approved"
    req = approved_request(env)
    payment, req, warnings = pay(env, env.cashier, req, "10000.00")
    assert payment.entry.operation_type == "PAY_CASHIER" and "paid_without_document" in warnings
    assert bal(env.acc.office) == D("90000.00")
    assert ledger_balance(env, "1210", req) == D("10000.00")
    assert ledger_balance(env, "5010", req) == D("0.00")  # оплата расход не признаёт (№37)
    assert (req.prepaid, req.recognized_total, req.payment_status) == (D("10000.00"), D("0.00"), "PARTIALLY_PAID")
    assert_identity(req)


def test_t06_partial_payments_statuses_and_reservation(env):
    req = approved_request(env)
    steps = [("10000.00", "PARTIALLY_PAID", "20000.00"), ("12000.00", "PARTIALLY_PAID", "8000.00"),
             ("8000.00", "PAID", "0.00")]
    for amount, status, left in steps:
        _, req, _ = pay(env, env.cashier, req, amount)
        with as_user(env.ceo):
            totals = selectors.totals(req)
        assert req.payment_status == status and totals["remaining_to_pay"] == D(left)
        assert reserve(req) == D(left)  # резерв уменьшается на сумму оплаты
    assert Payment.unscoped.filter(request=req).count() == 3
    assert JournalEntry.unscoped.filter(source_id=req.pk, operation_type="PAY_CASHIER").count() == 3
    assert ledger_balance(env, "1210", req) == D("30000.00") and bal(env.acc.office) == D("70000.00")
    assert_books_balanced(env.company)


def test_t09_over_limit_rejected_then_recorded_with_flag(env):
    req = approved_request(env, amount="5000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.cashier, req, "5000.01")
    assert code(e) == "exceeds_approved_amount" and bal(env.acc.office) == D("100000.00")
    with pytest.raises(DomainError):
        pay(env, env.cashier, req, "6000.00", performed_outside_platform=True)  # без причины нельзя
    payment, req, warnings = pay(env, env.cashier, req, "6000.00", performed_outside_platform=True,
                                 violation_reason="Поставщик поднял цену, оплачено на месте")
    assert payment.over_limit and req.has_over_limit and req.payment_status == "OVERPAID"
    assert "limit_violation_recorded" in warnings and payment.entry.description.startswith("[СВЕРХ ЛИМИТА]")
    assert reserve(req) == D("0.00")
    alloc = add_doc(env, env.accountant, req, "6000.00")
    verify(env, env.ceo, req, alloc)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.close(req.pk)
        assert "over_limit_not_approved" in e.value.details["blockers"]
        req, _ = services.approve_additional(req.pk, new_amount=D("6000.00"), comment="Согласовано")
    assert req.payment_status == "PAID"


def test_t11_idempotent_payment_and_duplicate_suspicion(env):
    req = approved_request(env)
    k = key()
    first, _, _ = pay(env, env.cashier, req, "4000.00", idempotency_key=k)
    again, _, _ = pay(env, env.cashier, req, "4000.00", idempotency_key=k)
    assert first.pk == again.pk and bal(env.acc.office) == D("96000.00")
    assert JournalEntry.unscoped.filter(source_id=req.pk, operation_type="PAY_CASHIER").count() == 1
    with pytest.raises(DomainError) as e:
        pay(env, env.cashier, req, "4000.00")  # новая оплата тех же реквизитов
    assert code(e) == "duplicate_suspected" and bal(env.acc.office) == D("96000.00")
    _, req, warnings = pay(env, env.cashier, req, "4000.00", confirm_not_duplicate=True, comment="Вторая партия")
    assert "duplicate_confirmed" in warnings and req.paid_total == D("8000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.cashier, req, "1.00", idempotency_key=k)
    assert code(e) == "idempotency_conflict"


def test_payment_rights_and_confidential_source(env):
    req = approved_request(env)  # инициатор и ответственный — бухгалтер
    for user, account in ((env.cashier, env.acc.bank), (env.accountant, env.acc.office),
                          (env.cashier, env.acc.home), (env.accountant, env.acc.onhand),
                          (env.requester, env.acc.office)):
        with pytest.raises(DomainError) as e:
            pay(env, user, req, "100.00", account=account)
        assert e.value.status_code == 404  # чужой и конфиденциальный счёт неотличимы от несуществующего
    other = approved_request(env, user=env.requester, amount="5000.00")
    with pytest.raises(DomainError) as e:
        pay(env, env.accountant, other, "100.00", account=env.acc.bank)  # чужая неназначенная заявка
    assert e.value.status_code == 404
    _, req, _ = pay(env, env.accountant, req, "1000.00", account=env.acc.bank)
    from apps.treasury.tests.conftest import fund
    fund(env.ceo, env.acc.onhand, "5000.00")
    payment, req, _ = pay(env, env.ceo, req, "2000.00", account=env.acc.onhand)
    assert payment.is_confidential and payment.entry.operation_type == "PAY_CEO" and payment.entry.is_confidential
    from apps.requests.api.serializers import payment_out
    with as_user(env.accountant):
        hidden = payment_out(payment)
    assert "source_kind" not in hidden and "source_money_account_id" not in hidden
    assert req.paid_total == D("3000.00")


def test_supplier_refund_within_prepaid_restores_reservation(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "10000.00")
    with as_user(env.cashier):
        row, req = services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("4000.00"),
                                   idempotency_key=key())
        with pytest.raises(DomainError) as e:
            services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("6000.01"), idempotency_key=key())
    assert code(e) == "refund_exceeds_prepaid"
    assert row.entry.operation_type == "SUP_REFUND_CASH" and not row.must_return_to_cash
    assert (req.paid_net, req.prepaid, reserve(req)) == (D("6000.00"), D("6000.00"), D("24000.00"))
    assert bal(env.acc.office) == D("94000.00") and ledger_balance(env, "1210", req) == D("6000.00")
    assert_identity(req)


# ---------------------------------------------------------------- документы и признание расхода

def test_t07_expense_recognized_only_after_verification_with_fact_date(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "22000.00")
    fact = TODAY - dt.timedelta(days=3)
    alloc = add_doc(env, env.accountant, req, "18000.00", received_on=fact)
    req = refresh(req)
    with as_user(env.ceo):
        totals = selectors.totals(req)
    assert totals["documents_pending_verification"] == D("18000.00") and totals["expense_recognized"] == D("0.00")
    assert ledger_balance(env, "5010", req) == D("0.00") and req.document_status == "PARTIAL"
    alloc, req, warnings = verify(env, env.ceo, req, alloc)
    rec = ExpenseRecognition.unscoped.get(allocation=alloc)
    assert (rec.entry.operation_type, rec.entry.entry_date, rec.entry.fact_date) == ("EXPENSE_RECOGNIZE", fact, fact)
    assert rec.account_code == "5010" and warnings == []
    line = EntryLine.unscoped.get(entry=rec.entry, side="DEBIT")
    assert (line.project_id, line.budget_item, line.payment_request_id) == (env.project.pk, "MATERIALS", req.pk)
    assert JournalEntry.unscoped.filter(source_id=req.pk, operation_type="SUP_OFFSET").count() == 1
    with as_user(env.ceo):
        totals = selectors.totals(req)
    assert totals == {"approved": D("30000.00"), "paid": D("22000.00"), "remaining_to_pay": D("8000.00"),
                      "expense_recognized": D("18000.00"), "documents_pending_verification": D("0.00"),
                      "paid_without_verified_documents": D("4000.00"), "recognized_unpaid": D("0.00"),
                      "refunded": D("0.00"), "over_limit": D("0.00")}
    assert ledger_balance(env, "5010", req) == D("18000.00")
    assert ledger_balance(env, "1210", req) == D("4000.00") and ledger_balance(env, "2010", req) == D("0.00")
    assert req.document_status == "PARTIAL"
    assert_identity(req)
    with pytest.raises(DomainError) as e:
        verify(env, env.ceo, req, alloc, result="DISCREPANCY", comment="поздно")
    assert code(e) == "already_recognized"
    assert_books_balanced(env.company)


def test_purchase_on_credit_then_payment_does_not_repeat_expense(env):
    req = approved_request(env)
    alloc = add_doc(env, env.accountant, req, "30000.00")
    _, req, _ = verify(env, env.ceo, req, alloc)
    rec = ExpenseRecognition.unscoped.get(allocation=alloc)
    assert rec.entry.operation_type == "PURCHASE_ON_CREDIT"
    assert (req.payable, ledger_balance(env, "2010", req)) == (D("30000.00"), D("30000.00"))
    _, req, _ = pay(env, env.cashier, req, "12000.00")
    assert ledger_balance(env, "5010", req) == D("30000.00")  # оплата долга расход не увеличивает
    assert (req.payable, req.prepaid) == (D("18000.00"), D("0.00"))
    assert ledger_balance(env, "2010", req) == D("18000.00") and ledger_balance(env, "1210", req) == D("0.00")
    assert_identity(req)


def test_fact_date_in_closed_period_posts_today_and_keeps_fact_date(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "5000.00")
    fact = TODAY - dt.timedelta(days=40)
    start = fact.replace(day=1)
    end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    with as_user(env.ceo):
        ledger.close_period(company_id=env.company.pk, actor_id=env.ceo.pk, period_type="MONTH",
                            start_date=start, end_date=end)
    alloc = add_doc(env, env.accountant, req, "5000.00", received_on=fact)
    alloc, req, warnings = verify(env, env.ceo, req, alloc)
    rec = ExpenseRecognition.unscoped.get(allocation=alloc)
    assert warnings == ["posted_in_current_period"]
    assert (rec.entry.entry_date, rec.entry.fact_date, rec.fact_date) == (TODAY, fact, fact)


def test_verification_rules_and_strict_question_43(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "10000.00")
    alloc = add_doc(env, env.accountant, req, "10000.00", received_on=None)
    for user in (env.cashier, env.requester, env.engineer):
        with pytest.raises(DomainError) as e:
            verify(env, user, req, alloc)
        assert e.value.status_code == 404
    with pytest.raises(DomainError) as e:
        verify(env, env.ceo, req, alloc)
    assert code(e) == "received_on_required"
    with pytest.raises(DomainError) as e:
        verify(env, env.ceo, req, alloc, received_on=TODAY + dt.timedelta(days=1))
    assert code(e) == "invalid_date"
    verify(env, env.accountant, req, alloc, received_on=TODAY)  # оплату проводил кассир — бухгалтер проверяет
    own = approved_request(env, amount="5000.00")
    pay(env, env.accountant, own, "1000.00", account=env.acc.bank)
    own_alloc = add_doc(env, env.accountant, own, "1000.00")
    with pytest.raises(DomainError) as e:
        verify(env, env.accountant, own, own_alloc)  # документы по собственным оплатам проверяет директор
    assert e.value.status_code == 404
    verify(env, env.ceo, own, own_alloc)
    assert refresh(own).recognized_total == D("1000.00")


def test_contract_and_payment_proof_do_not_recognize_expense(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "9000.00")
    contract = add_doc(env, env.accountant, req, "9000.00", doc_type="CONTRACT")
    cheque = add_doc(env, env.accountant, req, "9000.00", doc_type="CASH_RECEIPT", confirms_receipt=False)
    for alloc in (contract, cheque):
        _, req, _ = verify(env, env.ceo, req, alloc)
    assert req.recognized_total == D("0.00") and req.prepaid == D("9000.00")
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.register_document(req.pk, {"doc_type": "INVOICE", "document_date": TODAY, "amount": D("1"),
                                            "confirms_receipt": True,
                                            "file_ids": [upload_file(env.accountant).pk]}, key())
    assert code(e) == "document_does_not_confirm_receipt"
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.close(req.pk)
    assert "paid_without_verified_documents_outstanding" in e.value.details["blockers"]
    assert "missing_required_documents" in e.value.details["blockers"]  # договор один не засчитывается (T-16)


def test_duplicate_document_and_controlled_allocation(env):
    a, b = approved_request(env), approved_request(env, amount="5000.00")
    scan = PDF + b"scan-1"
    first = add_doc(env, env.accountant, a, "7000.00", number="Н-100", document_amount=D("10000.00"), content=scan)
    with pytest.raises(DomainError) as e:
        add_doc(env, env.accountant, b, "100.00", number="Н-100")  # те же реквизиты (T-12 без AI)
    assert code(e) == "duplicate_document"
    with pytest.raises(DomainError) as e:
        add_doc(env, env.accountant, b, "100.00", content=scan)  # тот же файл (хеш считает сервер)
    assert code(e) == "duplicate_document"
    source = first.document_id
    with as_user(env.accountant):
        with pytest.raises(DomainError) as e:
            services.register_document(b.pk, {"source_document_id": source, "amount": D("3000.01")}, key())
        assert code(e) == "allocation_exceeds_document"
        second, _ = services.register_document(b.pk, {"source_document_id": source, "amount": D("3000.00"),
                                                           "received_on": TODAY}, key())
        with pytest.raises(DomainError):
            services.register_document(a.pk, {"source_document_id": source, "amount": D("0.01")}, key())
    assert second.document_id == source
    pay(env, env.cashier, a, "7000.00")
    pay(env, env.cashier, b, "3000.00")
    verify(env, env.ceo, a, first)
    verify(env, env.ceo, b, second)
    with as_user(env.ceo):
        total = ledger_selectors.account_balance(env.company.pk, "5010").amount_base
    assert total == D("10000.00")  # один расход не использован дважды


def test_discrepancy_blocks_close_until_ceo_rejects_document(env):
    req = approved_request(env)
    pay(env, env.cashier, req, "3000.00")
    alloc = add_doc(env, env.accountant, req, "3500.00")
    with pytest.raises(DomainError) as e:
        verify(env, env.ceo, req, alloc, result="DISCREPANCY")
    assert code(e) == "reason_required"
    _, req, _ = verify(env, env.ceo, req, alloc, result="DISCREPANCY", comment="Сумма не совпадает с оплатой")
    assert req.document_status == "DISCREPANCY" and req.recognized_total == D("0.00")
    with as_user(env.ceo):
        assert "unresolved_discrepancy" in services.close_check(req.pk)["blockers"]
    with pytest.raises(DomainError) as e:
        verify(env, env.accountant, req, alloc, result="REJECTED", comment="сниму сам")
    assert e.value.status_code == 404
    _, req, _ = verify(env, env.ceo, req, alloc, result="REJECTED", comment="Документ заменён")
    assert req.document_status == "NONE"


def test_capital_asset_and_admin_expense_accounts(env):
    asset = approved_request(env, amount="8000.00", category="CAPITAL_ASSET", project=False)
    admin = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    labor = approved_request(env, amount="2000.00", category="PROJECT_LABOR")
    expected = {asset.pk: ("1500", "ASSET_RECOGNIZE"), admin.pk: ("6010", "EXPENSE_RECOGNIZE"),
                labor.pk: ("5020", "EXPENSE_RECOGNIZE")}
    for req in (asset, admin, labor):
        pay(env, env.cashier, req, str(req.approved_amount))
        alloc = add_doc(env, env.accountant, req, str(req.approved_amount), doc_type="ACKNOWLEDGEMENT")
        verify(env, env.ceo, req, alloc)
        rec = ExpenseRecognition.unscoped.get(request=req)
        assert (rec.account_code, rec.entry.operation_type) == expected[req.pk]
    with as_user(env.ceo):
        assert ledger_selectors.account_balance(env.company.pk, "6010").amount_base == D("900.00")
        assert ledger_selectors.account_balance(env.company.pk, "1500").amount_base == D("8000.00")


# ---------------------------------------------------------------- закрытие

def full_cycle(env, amount, category="STATIONERY", project=False):
    req = approved_request(env, amount=amount, category=category, project=project)
    pay(env, env.cashier, req, amount)
    alloc = add_doc(env, env.accountant, req, amount, doc_type="CASH_RECEIPT")
    _, req, _ = verify(env, env.ceo, req, alloc)
    return req


def test_t16_close_requires_documents_and_ceo_at_zero_limit(env):
    req = approved_request(env, amount="900.00", category="STATIONERY", project=False)
    pay(env, env.cashier, req, "900.00")
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.close(req.pk)  # закрытие без документов запрещено и директору
    assert {"missing_required_documents", "paid_without_verified_documents_outstanding"} <= set(
        e.value.details["blockers"])
    alloc = add_doc(env, env.accountant, req, "900.00", doc_type="CASH_RECEIPT")
    _, req, _ = verify(env, env.ceo, req, alloc)
    assert req.document_status == "VERIFIED"
    assert CompanySettings.unscoped.get(company=env.company).accountant_self_close_limit == D("0.00")
    with as_user(env.accountant):
        assert services.close_check(req.pk) == {"blockers": [], "requires_ceo": True}
        with pytest.raises(DomainError) as e:
            services.close(req.pk)  # лимит 0 — бухгалтер не закрывает ничего (решение №7)
        assert code(e) == "self_close_limit_exceeded" and e.value.details is None
    with as_user(env.cashier), pytest.raises(DomainError) as e:
        services.close(req.pk)
    assert e.value.status_code == 404
    with as_user(env.ceo):
        req = services.close(req.pk)
    assert req.is_closed and req.close_mode == "CEO"
    assert not Reservation.unscoped.filter(payment_request_id=req.pk, status="ACTIVE").exists()
    with pytest.raises(DomainError) as e:
        pay(env, env.cashier, req, "1.00")
    assert e.value.status_code in (404, 409)  # закрытая заявка для кассира не существует


def test_accountant_self_close_limit_boundary(env):
    CompanySettings.unscoped.filter(company=env.company).update(accountant_self_close_limit=D("5000.00"))
    at_limit, above = full_cycle(env, "5000.00"), full_cycle(env, "5000.01")
    with as_user(env.accountant):
        assert services.can_self_close(at_limit) and not services.can_self_close(above)
        closed = services.close(at_limit.pk)
        with pytest.raises(DomainError) as e:
            services.close(above.pk)
        assert code(e) == "self_close_limit_exceeded"
    assert closed.is_closed and closed.close_mode == "ACCOUNTANT_SELF"
    over = approved_request(env, amount="1000.00", category="STATIONERY", project=False)
    pay(env, env.cashier, over, "1200.00", performed_outside_platform=True, violation_reason="Доплата на месте")
    alloc = add_doc(env, env.accountant, over, "1200.00", doc_type="CASH_RECEIPT")
    verify(env, env.ceo, over, alloc)
    with as_user(env.ceo):
        services.approve_additional(over.pk, new_amount=D("1200.00"), comment="Согласовано")
    with as_user(env.accountant), pytest.raises(DomainError) as e:
        services.close(over.pk)  # было превышение — закрывает только директор
    assert code(e) == "self_close_limit_exceeded"


# ---------------------------------------------------------------- бюджет (решение №28)

def occupancy(env, item="MATERIALS"):
    return selectors.budget_occupancy(env.project.pk, item)


def test_t10_budget_threshold_overrun_and_occupancy(env):
    assert occupancy(env) == D("0.00")
    make_request(env, env.accountant, "20000.00")  # черновик бюджет не занимает
    assert occupancy(env) == D("0.00")
    first = approved_request(env, amount="30000.00")
    assert occupancy(env) == D("30000.00")
    second = make_request(env, env.accountant, "15000.00")
    with as_user(env.accountant):
        services.submit(second.pk)
    with as_user(env.ceo):
        second, warnings = services.approve(second.pk)
    assert warnings == ["budget_warning_threshold"] and occupancy(env) == D("45000.00")  # 90 % ≥ порога 80 %
    third = make_request(env, env.accountant, "5000.01")
    with as_user(env.accountant):
        services.submit(third.pk)
    with as_user(env.ceo):
        with pytest.raises(DomainError) as e:
            services.approve(third.pk)
        assert code(e) == "budget_exceeded"
        with pytest.raises(DomainError) as e:
            services.approve(third.pk, allow_budget_overrun=True)  # без причины нельзя
        assert code(e) == "reason_required"
        third, warnings = services.approve(third.pk, allow_budget_overrun=True, overrun_reason="Срочная докупка")
    assert warnings == ["budget_exceeded_approved"] and third.budget_overrun
    approval = BudgetOverrunApproval.unscoped.get(payment_request_id=third.pk)
    assert approval.amount == D("0.01") and occupancy(env) == D("50000.01")
    assert refresh(first).approval_status == "APPROVED"


def test_occupancy_is_max_of_approved_paid_recognized_with_refunds_and_close(env):
    req = approved_request(env, amount="10000.00")
    pay(env, env.cashier, req, "4000.00")
    assert occupancy(env) == D("10000.00")  # max(утверждено 10000, оплачено 4000, признано 0)
    pay(env, env.cashier, req, "8000.00", performed_outside_platform=True, violation_reason="Доплата")
    assert occupancy(env) == D("12000.00")  # оплачено больше утверждённого
    with as_user(env.cashier):
        services.refund(req.pk, money_account_id=env.acc.office.pk, amount=D("3000.00"), idempotency_key=key())
    assert occupancy(env) == D("10000.00")  # возврат уменьшает «оплачено»
    alloc = add_doc(env, env.accountant, req, "9000.00")
    verify(env, env.ceo, req, alloc)
    proof = add_doc(env, env.accountant, req, "9000.00", doc_type="CASH_RECEIPT", confirms_receipt=False)
    verify(env, env.ceo, req, proof)
    with as_user(env.ceo):
        services.close(req.pk)
    assert occupancy(env) == D("9000.00")  # закрытая: max(оплачено 9000, признано 9000)
    cancelled = approved_request(env, amount="7000.00")
    with as_user(env.ceo):
        services.cancel(cancelled.pk)
    assert occupancy(env) == D("9000.00")  # отменённая без оплат бюджет не занимает
    with as_user(env.ceo):
        check = project_services.check_budget(env.project.pk, "MATERIALS", D("1000.00"))
    assert (check.occupied, check.state) == (D("9000.00"), "OK")


def test_project_request_requires_open_project_and_budget_item(env):
    with pytest.raises(DomainError) as e:
        make_request(env, env.requester, project=False)  # категория проекта без проекта
    assert code(e) == "project_required"
    env.project.status = "COMPLETED"
    env.project.save()
    with pytest.raises(DomainError) as e:
        make_request(env, env.requester)
    assert code(e) == "project_not_open"


# ---------------------------------------------------------------- видимость

def test_visibility_by_role(env):
    mine = make_request(env, env.requester)
    approved = approved_request(env)  # бухгалтера
    expectations = {"CEO": {mine.pk, approved.pk}, "REQUESTER": {mine.pk}, "ACCOUNTANT": {approved.pk},
                    "CASHIER": {approved.pk}, "CHIEF_ENGINEER": set()}
    for role, visible in expectations.items():
        with as_user(env.users[role]):
            assert set(selectors.visible_requests().values_list("pk", flat=True)) == visible
            assert (selectors.get_request(mine.pk) is not None) == (mine.pk in visible)
    with as_user(env.requester):
        assert set(selectors.totals(mine)) == {"approved", "paid", "remaining_to_pay"}  # без резервов и долгов

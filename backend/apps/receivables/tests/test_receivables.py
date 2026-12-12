"""Поступления заказчиков и приёмка работ (T-01, T-25): аванс — не доход, выручка только по приёмке,
автозачёт аванса, наличные — на 1005, модуль существует только для директора. Данные вымышленные."""
import uuid
from decimal import Decimal as D  # noqa: I001

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.api_errors import DomainError
from apps.core.context import company_context
from apps.core.rls import rls_context
from apps.counterparties.models import Customer
from apps.ledger import selectors as ledger_selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.projects import services as project_services
from apps.projects.models import Contract, Project
from apps.receivables import selectors, services
from apps.receivables.models import CustomerReceipt, WorkAcceptance
from apps.treasury.tests.conftest import bal, fund, make_accounts

pytestmark = pytest.mark.django_db
ROLES = ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"]


def key():
    return f"k-{uuid.uuid4()}"


@pytest.fixture
def deal(company, users):
    acc = make_accounts(company, users)
    customer = Customer.unscoped.create(company=company, name="ООО «Тест-Заказчик»")
    project = Project.unscoped.create(company=company, code="PRJ-R1", name="Объект «Приёмка»", status="ACTIVE",
                                      customer=customer)
    contract = Contract.unscoped.create(company=company, project=project, number="Д-1", amount=D("100000.00"))
    return type("Deal", (), {"company": company, "ceo": users["CEO"], "users": users, "acc": acc,
                             "customer": customer, "project": project, "contract": contract})


def as_ceo(deal):
    return company_context(deal.company.pk, deal.ceo.pk, "CEO")


def receipt(deal, amount, kind="ADVANCE", account=None, **kw):
    with as_ceo(deal):
        row, _ = services.register_receipt({"contract_id": deal.contract.pk, "kind": kind, "amount": D(amount),
                                            "money_account_id": (account or deal.acc.onhand).pk, **kw}, key())
    return row


def accept(deal, amount, **kw):
    with as_ceo(deal):
        row, _ = services.accept_work({"contract_id": deal.contract.pk, "amount": D(amount), **kw}, key())
    return row


def balance(deal, account):
    with as_ceo(deal):
        return ledger_selectors.account_balance(deal.company.pk, account, counterparty_id=deal.customer.pk,
                                                project_id=deal.project.pk).amount_base


def test_t25_advance_is_not_income_and_is_offset_on_acceptance(deal):
    row = receipt(deal, "60000.00")
    assert (row.method, row.advance_part, row.receivable_part) == ("CASH", D("60000.00"), D("0.00"))
    assert row.advance_entry.operation_type == "CUST_ADVANCE" and row.advance_entry.is_confidential
    assert bal(deal.acc.onhand) == D("60000.00")  # наличные заказчика — на 1005
    assert balance(deal, "2020") == D("60000.00") and balance(deal, "4010") == D("0.00")  # аванс — не доход
    first = accept(deal, "40000.00")
    assert first.entry.operation_type == "REVENUE_ACCEPT" and first.offset_entry.operation_type == "ADVANCE_OFFSET"
    assert first.offset_amount == D("40000.00")
    assert (balance(deal, "4010"), balance(deal, "2020"), balance(deal, "1200")) == (
        D("40000.00"), D("20000.00"), D("0.00"))
    second = accept(deal, "50000.00")
    assert second.offset_amount == D("20000.00")  # зачтён остаток аванса
    assert (balance(deal, "4010"), balance(deal, "2020"), balance(deal, "1200")) == (
        D("90000.00"), D("0.00"), D("30000.00"))
    pos = selectors.contract_position(deal.contract.pk)
    assert (pos.advance_balance, pos.receivable) == (D("0.00"), D("30000.00"))
    assert bal(deal.acc.onhand) == D("60000.00")  # приёмка денег не касается


def test_payment_for_accepted_work_then_excess_becomes_advance(deal):
    accept(deal, "30000.00")
    assert balance(deal, "1200") == D("30000.00")
    fund(deal.ceo, deal.acc.bank, "0.01")
    with pytest.raises(DomainError) as e:  # решение №82: при открытой дебиторке без явного распределения — отказ
        receipt(deal, "35000.00", kind="PARTIAL", account=deal.acc.bank)
    assert e.value.code == "allocation_required"
    row = receipt(deal, "35000.00", kind="PARTIAL", account=deal.acc.bank, allocations=[
        {"target": "RECEIVABLE", "contract_id": deal.contract.pk, "amount": D("30000.00")},
        {"target": "ADVANCE", "contract_id": deal.contract.pk, "amount": D("5000.00")}])
    assert (row.method, row.receivable_part, row.advance_part) == ("NONCASH", D("30000.00"), D("5000.00"))
    # одна проводка на поступление (матрица): Дт деньги / Кт 1200 + Кт 2020 второй строкой
    assert row.payment_entry_id == row.advance_entry_id and row.payment_entry.operation_type == "CUST_PAYMENT"
    assert (row.payment_entry.source_type, row.payment_entry.source_id) == ("customer_receipt", row.pk)
    assert (balance(deal, "1200"), balance(deal, "2020"), balance(deal, "4010")) == (
        D("0.00"), D("5000.00"), D("30000.00"))  # оплата выручку не увеличивает
    report = selectors.receivables_report([deal.contract])[0]
    assert (report["receivable"], report["remaining_contract_value"], report["advance_balance"]) == (
        D("0.00"), D("70000.00"), D("5000.00"))  # неоплаченный остаток договора долгом не считается


def test_cash_only_to_ceo_on_hand_and_validation(deal):
    for account in (deal.acc.office, deal.acc.home):
        with pytest.raises(DomainError) as e:
            receipt(deal, "100.00", account=account)
        assert e.value.code == "invalid_account"
    with pytest.raises(DomainError) as e:
        receipt(deal, "100.00", account=deal.acc.home_usd)
    assert e.value.code == "invalid_account"
    with pytest.raises(DomainError) as e:
        receipt(deal, "100.00", kind="REFUND")
    assert e.value.code == "invalid_kind"
    with pytest.raises(DomainError) as e:
        accept(deal, "100000.01")
    assert e.value.code == "exceeds_contract_amount"
    with pytest.raises(DomainError):
        accept(deal, "0.00")
    assert not JournalEntry.unscoped.filter(company=deal.company).exclude(operation_type__startswith="OPENING").exists()


def test_idempotency_and_contract_lock(deal):
    k = key()
    data = {"contract_id": deal.contract.pk, "kind": "ADVANCE", "amount": D("1000.00"),
            "money_account_id": deal.acc.onhand.pk}
    with as_ceo(deal):
        first, created = services.register_receipt(data, k)
        again, created_again = services.register_receipt(data, k)
        a1, _ = services.accept_work({"contract_id": deal.contract.pk, "amount": D("500.00")}, k)
        a2, _ = services.accept_work({"contract_id": deal.contract.pk, "amount": D("500.00")}, k)
    assert first.pk == again.pk and created and not created_again and a1.pk == a2.pk
    assert bal(deal.acc.onhand) == D("1000.00") and CustomerReceipt.unscoped.count() == 1
    assert WorkAcceptance.unscoped.count() == 1 and balance(deal, "4010") == D("500.00")
    with as_ceo(deal):
        assert project_services.contract_has_operations(deal.contract.pk)


def test_customer_refund_within_advance(deal):
    receipt(deal, "10000.00")
    with as_ceo(deal):
        with pytest.raises(DomainError) as e:
            services.refund_customer({"contract_id": deal.contract.pk, "amount": D("10000.01"),
                                      "money_account_id": deal.acc.onhand.pk, "reason": "Расторжение"}, key())
        assert e.value.code == "refund_exceeds_advance"
        with pytest.raises(DomainError) as e:
            services.refund_customer({"contract_id": deal.contract.pk, "amount": D("1.00"),
                                      "money_account_id": deal.acc.onhand.pk, "reason": " "}, key())
        assert e.value.code == "reason_required"
        row, _ = services.refund_customer({"contract_id": deal.contract.pk, "amount": D("4000.00"),
                                           "money_account_id": deal.acc.onhand.pk, "reason": "Расторжение"}, key())
    assert row.entry.operation_type == "CUST_REFUND_ADV" and bal(deal.acc.onhand) == D("6000.00")
    assert balance(deal, "2020") == D("6000.00") and balance(deal, "4010") == D("0.00")


@pytest.mark.parametrize("role", ROLES)
def test_module_does_not_exist_for_non_ceo(deal, api_client_for, role):
    row = receipt(deal, "5000.00")
    acceptance = accept(deal, "1000.00")
    client = api_client_for(role)
    head = {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}
    responses = [
        client.get("/api/v1/customer-receipts"), client.get(f"/api/v1/customer-receipts/{row.pk}"),
        client.get(f"/api/v1/customer-receipts/{uuid.uuid4()}"), client.get("/api/v1/work-acceptances"),
        client.get(f"/api/v1/work-acceptances/{acceptance.pk}"), client.get("/api/v1/receivables"),
        client.post("/api/v1/customer-receipts", {}, format="json", **head),
        client.post("/api/v1/work-acceptances", {}, format="json", **head),
        client.post("/api/v1/customer-refunds", {}, format="json", **head),
    ]
    assert [r.status_code for r in responses] == [404] * 9
    assert len({r.content for r in responses}) == 1
    user = deal.users[role]
    with company_context(deal.company.pk, user.pk, role):
        for call in (lambda: services.register_receipt({}, key()), lambda: services.accept_work({}, key()),
                     lambda: services.refund_customer({}, key())):
            with pytest.raises(DomainError) as e:
                call()
            assert e.value.status_code == 404


def test_api_ceo_flow_amounts_as_strings(deal, api_client_for):
    ceo = api_client_for("CEO")
    head = lambda: {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}  # noqa: E731
    created = ceo.post("/api/v1/customer-receipts", {"contract_id": str(deal.contract.pk), "kind": "ADVANCE",
                                                    "amount": "60000.00", "money_account_id": str(deal.acc.onhand.pk)},
                       format="json", **head())
    assert created.status_code == 201 and created.json()["advance"] == "60000.00"
    accepted = ceo.post("/api/v1/work-acceptances", {"contract_id": str(deal.contract.pk), "amount": "80000.00"},
                        format="json", **head())
    assert accepted.status_code == 201, accepted.content
    assert (accepted.json()["advance_offset"], accepted.json()["to_pay"]) == ("60000.00", "20000.00")
    report = ceo.get("/api/v1/receivables").json()["results"][0]
    assert report["receivable"] == "20000.00" and report["remaining_contract_value"] == "20000.00"
    assert ceo.post("/api/v1/work-acceptances", {"contract_id": str(deal.contract.pk), "amount": "1.00"},
                    format="json").status_code == 400  # без Idempotency-Key


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_db_level_receipts_hidden_from_non_ceo_and_immutable(deal):
    row = receipt(deal, "5000.00")
    accountant = deal.users["ACCOUNTANT"]
    with rls_context(deal.company.pk, accountant.pk, "ACCOUNTANT"):
        assert CustomerReceipt.unscoped.count() == 0  # RLS: строки не существуют даже мимо приложения
    with rls_context(deal.company.pk, deal.ceo.pk, "CEO"):
        assert CustomerReceipt.unscoped.count() == 1
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE receivables_customer_receipt SET amount = 1 WHERE id = %s", [row.pk])


def test_customer_refund_in_foreign_currency_keeps_advance_cost(deal):
    """Возврат аванса в USD: 2020 списывается по стоимости получения, разница с балансовой стоимостью валюты —
    реализованная курсовая; сальдо аванса в TJS после полного возврата равно нулю."""
    from apps.treasury import services as treasury

    with as_ceo(deal):
        usd = treasury.create_money_account(company_id=deal.company.pk, actor_id=deal.ceo.pk, kind="CEO_ON_HAND",
                                            name="Деньги у директора USD", currency="USD",
                                            responsible_user_id=None)
    contract = Contract.unscoped.create(company=deal.company, project=deal.project, number="Д-USD",
                                        amount=D("5000.00"), currency_id="USD")
    with as_ceo(deal):
        services.register_receipt({"contract_id": contract.pk, "kind": "ADVANCE", "amount": D("1000.00"),
                                   "money_account_id": usd.pk, "fx_rate": "10.00000000"}, key())
        services.register_receipt({"contract_id": contract.pk, "kind": "ADVANCE", "amount": D("1000.00"),
                                   "money_account_id": usd.pk, "fx_rate": "12.00000000"}, key())
        pos = selectors.contract_position(contract.pk)
        assert (pos.advance_balance, pos.advance_base) == (D("2000.00"), D("22000.00"))
        part, _ = services.refund_customer({"contract_id": contract.pk, "amount": D("500.00"),
                                            "money_account_id": usd.pk, "reason": "Частичный возврат"}, key())
        assert part.amount_base == D("5500.00") and part.entry.operation_type == "CUST_REFUND_ADV"
        services.refund_customer({"contract_id": contract.pk, "amount": D("1500.00"),
                                  "money_account_id": usd.pk, "reason": "Расторжение"}, key())
        pos = selectors.contract_position(contract.pk)
    assert (pos.advance_balance, pos.advance_base) == (D("0.00"), D("0.00"))
    assert bal(usd) == D("0.00") and balance(deal, "2020") == D("0.00")


def test_overdue_only_for_accepted_work_past_stage_due_date(deal):
    """ТЗ п. 19: просрочка — принятые и не оплаченные в срок работы, а не вся неоплаченная стоимость договора."""
    import datetime as dt

    from apps.core.timeutils import business_today
    from apps.projects.models import ContractStage

    today = business_today()

    def stage(pos, amount, **kw):
        return ContractStage.unscoped.create(company=deal.company, contract=deal.contract, position=pos,
                                             name=f"Этап {pos}", stage_type="MILESTONE", amount=D(amount), **kw)

    late = stage(1, "30000.00", due_condition="FIXED_DATE", due_date=today - dt.timedelta(days=10))
    soon = stage(2, "30000.00", due_condition="AFTER_ACCEPTANCE", due_days=15)
    report = selectors.receivables_report([deal.contract])[0]
    assert (report["overdue"], report["receivable"]) == (D("0.00"), D("0.00"))  # ничего не принято — долга нет
    receipt(deal, "10000.00")                                  # аванс
    accept(deal, "30000.00", stage_id=late.pk, accepted_on=today - dt.timedelta(days=20))
    accept(deal, "20000.00", stage_id=soon.pk, accepted_on=today)
    accept(deal, "5000.00")                                    # без этапа: срок договором не определён
    report = selectors.receivables_report([deal.contract])[0]
    assert report["receivable"] == D("45000.00")
    # аванс 10 000 зачтён в самую раннюю по сроку приёмку
    assert (report["overdue"], report["receivable_not_due"], report["receivable_due_date_undefined"]) == (
        D("20000.00"), D("20000.00"), D("5000.00"))
    assert report["oldest_overdue_due_date"] == late.due_date and report["days_overdue"] == 10
    assert report["remaining_contract_value"] == D("45000.00")  # остаток договора в просрочку не входит
    receipt(deal, "20000.00", kind="PARTIAL", allocations=[    # оплата принятых работ гасит просрочку первой
        {"target": "RECEIVABLE", "contract_id": deal.contract.pk, "amount": D("20000.00")}])
    report = selectors.receivables_report([deal.contract])[0]
    assert (report["overdue"], report["receivable"], report["days_overdue"]) == (D("0.00"), D("25000.00"), 0)


def test_customer_entries_carry_source_and_are_not_reversible_separately(deal):
    """До появления обработчика сторно проводки расчётов с заказчиком корректировкой не сторнируются."""
    from apps.adjustments import services as adjustments
    from apps.core.context import company_context
    from apps.ledger.models import EntryLine, JournalEntry

    adv = receipt(deal, "60000.00")
    acc = accept(deal, "50000.00")
    assert (adv.advance_entry.source_type, adv.advance_entry.source_id) == ("customer_receipt", adv.pk)
    offset = JournalEntry.unscoped.get(pk=acc.offset_entry_id)
    assert (acc.entry.source_type, acc.entry.source_id) == ("work_acceptance", acc.pk)
    assert (offset.source_type, offset.source_id, offset.approved_by_id) == ("work_acceptance", acc.pk, deal.ceo.pk)
    assert all(ln.project_id and ln.counterparty_id for ln in EntryLine.unscoped.filter(entry=offset))
    for entry_id in (adv.advance_entry_id, acc.entry_id, acc.offset_entry_id):
        with company_context(deal.company.pk, deal.ceo.pk, "CEO"), pytest.raises(Exception) as exc:
            adjustments.request_adjustment(company_id=deal.company.pk, actor_id=deal.ceo.pk,
                                           target_type="journal_entry", target_id=entry_id, reason="x",
                                           idempotency_key=key())
        assert "не сторнируются" in str(exc.value)
    assert (balance(deal, "2020"), balance(deal, "1200")) == (D("10000.00"), D("0.00"))


# ------------------------------------------------------------------ решение №82: распределение поступления CEO


def second_contract(deal, number="Д-2", amount="50000.00"):
    project = Project.unscoped.create(company=deal.company, code=f"PRJ-{number}", name=f"Объект {number}",
                                      status="ACTIVE", customer=deal.customer)
    return Contract.unscoped.create(company=deal.company, project=project, number=number, amount=D(amount))


def test_82_no_automatic_allocation_and_summary_shows_debt(deal):
    acceptance = accept(deal, "30000.00")
    other = second_contract(deal)
    with as_ceo(deal):
        s = services.allocation_summary(deal.customer.pk, "TJS")
    assert s["allocation_required"] is True and s["total_receivable"] == D("30000.00")
    row = {c["contract_id"]: c for c in s["contracts"]}[str(deal.contract.pk)]
    assert row["receivable"] == D("30000.00") and row["project_name"] == deal.project.name
    assert row["open_acceptances"][0]["work_acceptance_id"] == str(acceptance.pk)
    assert {c["contract_id"] for c in s["contracts"]} == {str(deal.contract.pk), str(other.pk)}
    # долг на одном договоре блокирует «автоматический аванс» и по другому договору того же заказчика
    for contract in (deal.contract, other):
        with as_ceo(deal), pytest.raises(DomainError) as e:
            services.register_receipt({"contract_id": contract.pk, "kind": "ADVANCE", "amount": D("100.00"),
                                       "money_account_id": deal.acc.onhand.pk}, key())
        assert e.value.code == "allocation_required"
    assert not CustomerReceipt.unscoped.exists()


@pytest.mark.parametrize("plan,code", [
    ([("RECEIVABLE", "20000.00")], "allocation_sum_mismatch"),                     # меньше поступления
    ([("RECEIVABLE", "20000.00"), ("ADVANCE", "6000.00")], "allocation_sum_mismatch"),  # больше
    ([("RECEIVABLE", "25000.00")], "allocation_exceeds_receivable"),              # больше долга
])
def test_82_allocation_must_match_receipt_and_debt(deal, plan, code):
    accept(deal, "20000.00")
    amount = "25000.00"
    with as_ceo(deal), pytest.raises(DomainError) as e:
        services.register_receipt({"contract_id": deal.contract.pk, "kind": "PARTIAL", "amount": D(amount),
                                   "money_account_id": deal.acc.onhand.pk,
                                   "allocations": [{"target": t, "contract_id": deal.contract.pk, "amount": D(a)}
                                                   for t, a in plan]}, key())
    assert e.value.code == code
    assert balance(deal, "1200") == D("20000.00") and not CustomerReceipt.unscoped.exists()


def test_82_ceo_choices_all_debt_all_advance_split_across_contracts(deal):
    first = accept(deal, "20000.00")
    other = second_contract(deal)
    with as_ceo(deal):
        services.accept_work({"contract_id": other.pk, "amount": D("10000.00")}, key())
    # вариант «всё в аванс» при открытом долге — разрешён явным решением
    adv = receipt(deal, "5000.00", kind="ADVANCE", allocations=[
        {"target": "ADVANCE", "contract_id": deal.contract.pk, "amount": D("5000.00")}])
    assert (adv.receivable_part, adv.advance_part) == (D("0.00"), D("5000.00"))
    assert balance(deal, "1200") == D("20000.00")  # долг не тронут — автоматики нет
    # частично: долг по приёмке первого договора, долг второго договора и аванс — одной проводкой
    row = receipt(deal, "33000.00", kind="PARTIAL", allocations=[
        {"target": "RECEIVABLE", "work_acceptance_id": first.pk, "amount": D("20000.00")},
        {"target": "RECEIVABLE", "contract_id": other.pk, "amount": D("10000.00")},
        {"target": "ADVANCE", "contract_id": other.pk, "amount": D("3000.00")}])
    assert row.payment_entry_id == row.advance_entry_id
    with as_ceo(deal):
        lines = sorted((ln.account_code, ln.side, ln.amount_base) for ln in row.payment_entry.lines.all())
    assert lines == [("1005", "DEBIT", D("33000.00")), ("1200", "CREDIT", D("10000.00")),
                     ("1200", "CREDIT", D("20000.00")), ("2020", "CREDIT", D("3000.00"))]
    assert selectors.contract_position(deal.contract.pk).receivable == D("0.00")
    pos = selectors.contract_position(other.pk)
    assert (pos.receivable, pos.advance_balance) == (D("0.00"), D("3000.00"))
    with as_ceo(deal):
        assert row.allocations.count() == 3
    from apps.audit.models import AuditEvent
    with as_ceo(deal):
        ev = AuditEvent.objects.filter(action="receivables.receipt_registered", object_id=row.pk).get()
    assert ev.data["decision"] == "CEO_ALLOCATION" and len(ev.data["allocations"]) == 3


def test_82_validation_kind_foreign_customer_and_fx(deal):
    accept(deal, "1000.00")
    stranger = Customer.unscoped.create(company=deal.company, name="Чужой заказчик")
    sp = Project.unscoped.create(company=deal.company, code="PRJ-X", name="X", status="ACTIVE", customer=stranger)
    sc = Contract.unscoped.create(company=deal.company, project=sp, number="Д-X", amount=D("1000.00"))
    cases = [
        ({"kind": "ADVANCE", "allocations": [{"target": "RECEIVABLE", "contract_id": deal.contract.pk,
                                              "amount": D("1000.00")}]}, "kind_mismatch"),
        ({"kind": "PARTIAL", "allocations": [{"target": "ADVANCE", "contract_id": sc.pk,
                                              "amount": D("1000.00")}]}, "invalid_allocation"),
        ({"kind": "PARTIAL", "allocations": [{"target": "BONUS", "contract_id": deal.contract.pk,
                                              "amount": D("1000.00")}]}, "invalid_allocation"),
    ]
    for extra, code in cases:
        with as_ceo(deal), pytest.raises(DomainError) as e:
            services.register_receipt({"contract_id": deal.contract.pk, "amount": D("1000.00"),
                                       "money_account_id": deal.acc.onhand.pk, **extra}, key())
        assert e.value.code == code, extra
    from apps.treasury import services as treasury
    with as_ceo(deal):
        usd = treasury.create_money_account(company_id=deal.company.pk, actor_id=deal.ceo.pk, kind="CEO_ON_HAND",
                                            name="USD", currency="USD", responsible_user_id=None)
    uc = Contract.unscoped.create(company=deal.company, project=deal.project, number="Д-U", amount=D("900.00"),
                                  currency_id="USD")
    with as_ceo(deal):
        services.accept_work({"contract_id": uc.pk, "amount": D("100.00"), "fx_rate": "10.00000000"}, key())
        # R2: валютная дебиторка гасится по балансовой стоимости (курс признания 10), разница — 4030/6050
        part, _ = services.register_receipt({"contract_id": uc.pk, "kind": "PARTIAL", "amount": D("60.00"),
                                             "money_account_id": usd.pk, "fx_rate": "11.00000000", "allocations": [
                                                 {"target": "RECEIVABLE", "contract_id": uc.pk,
                                                  "amount": D("60.00")}]}, key())
        lines = {(ln.account.code, ln.side): (ln.amount, ln.amount_base)
                 for ln in EntryLine.unscoped.filter(entry_id=part.payment_entry_id)}
        assert lines[("1200", "CREDIT")] == (D("60.00"), D("600.00"))
        assert lines[("4030", "CREDIT")][1] == D("60.00") and lines[(usd_code(usd), "DEBIT")][1] == D("660.00")
        rest, _ = services.register_receipt({"contract_id": uc.pk, "kind": "FINAL", "amount": D("60.00"),
                                             "money_account_id": usd.pk, "fx_rate": "9.00000000", "allocations": [
                                                 {"target": "RECEIVABLE", "contract_id": uc.pk, "amount": D("40.00")},
                                                 {"target": "ADVANCE", "contract_id": uc.pk, "amount": D("20.00")}]},
                                            key())
        lines = {(ln.account.code, ln.side): ln.amount_base
                 for ln in EntryLine.unscoped.filter(entry_id=rest.payment_entry_id)}
        assert lines[("1200", "CREDIT")] == D("400.00") and lines[("2020", "CREDIT")] == D("180.00")
        assert lines[("6050", "DEBIT")] == D("40.00") and lines[(usd_code(usd), "DEBIT")] == D("540.00")
        pos = selectors.contract_position(uc.pk)
        assert pos.receivable == D("0.00") and pos.receivable_base == D("0.00")
        adv, _ = services.register_receipt({"contract_id": uc.pk, "kind": "ADVANCE", "amount": D("100.00"),
                                            "money_account_id": usd.pk, "fx_rate": "11.00000000", "allocations": [
                                                {"target": "ADVANCE", "contract_id": uc.pk, "amount": D("100.00")}]},
                                           key())
    assert adv.advance_base == D("1100.00")


def test_82_idempotent_replay_and_api(deal, api_client_for):
    accept(deal, "1000.00")
    ceo = api_client_for("CEO")
    body = {"kind": "PARTIAL", "amount": "1500.00", "money_account_id": str(deal.acc.onhand.pk), "allocations": [
        {"target": "RECEIVABLE", "contract_id": str(deal.contract.pk), "amount": "1000.00"},
        {"target": "ADVANCE", "contract_id": str(deal.contract.pk), "amount": "500.00"}]}
    head = {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}
    first = ceo.post("/api/v1/customer-receipts", body, format="json", **head)
    again = ceo.post("/api/v1/customer-receipts", body, format="json", **head)
    assert (first.status_code, again.status_code) == (201, 200), first.content
    assert first.json()["id"] == again.json()["id"] and len(first.json()["allocations"]) == 2
    assert CustomerReceipt.unscoped.count() == 1 and balance(deal, "1200") == D("0.00")
    summary = ceo.get(f"/api/v1/customer-receipts/allocation-summary?customer_id={deal.customer.pk}")
    assert summary.status_code == 200 and summary.json()["total_receivable"] == "0.00"
    assert summary.json()["contracts"][0]["advance_balance"] == "500.00"
    missing = ceo.post("/api/v1/customer-receipts", {**body, "allocations": []}, format="json",
                       HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert missing.status_code == 400  # нет ни договора, ни распределения


@pytest.mark.parametrize("role", ROLES)
def test_82_summary_does_not_exist_for_non_ceo(deal, api_client_for, role):
    accept(deal, "1000.00")
    client = api_client_for(role)
    known = client.get(f"/api/v1/customer-receipts/allocation-summary?customer_id={deal.customer.pk}")
    unknown = client.get(f"/api/v1/customer-receipts/{uuid.uuid4()}")
    assert known.status_code == unknown.status_code == 404 and known.content == unknown.content


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_82_parallel_allocations_cannot_overpay_debt(deal):
    import threading

    accept(deal, "1000.00")
    results, barrier = [], threading.Barrier(4)

    def worker():
        try:
            barrier.wait(timeout=10)
            with as_ceo(deal):
                services.register_receipt({"contract_id": deal.contract.pk, "kind": "PARTIAL",
                                           "amount": D("1000.00"), "money_account_id": deal.acc.onhand.pk,
                                           "allocations": [{"target": "RECEIVABLE", "contract_id": deal.contract.pk,
                                                            "amount": D("1000.00")}]}, key())
            results.append("ok")
        except DomainError as exc:
            results.append(exc.code)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    assert sorted(results) == ["allocation_exceeds_receivable"] * 3 + ["ok"], results
    assert balance(deal, "1200") == D("0.00")
    with as_ceo(deal):
        assert CustomerReceipt.objects.count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_82_allocations_hidden_from_non_ceo_in_db(deal):
    accept(deal, "1000.00")
    receipt(deal, "1000.00", kind="PARTIAL", allocations=[
        {"target": "RECEIVABLE", "contract_id": deal.contract.pk, "amount": D("1000.00")}])
    from apps.receivables.models import ReceiptAllocation
    for role in ROLES:
        user = deal.users[role]
        with rls_context(deal.company.pk, user.pk, role):
            assert ReceiptAllocation.unscoped.count() == 0
    with rls_context(deal.company.pk, deal.ceo.pk, "CEO"):
        assert ReceiptAllocation.unscoped.count() == 1
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE receivables_receipt_allocation SET amount = 1")


def usd_code(account):
    return account.ledger_code

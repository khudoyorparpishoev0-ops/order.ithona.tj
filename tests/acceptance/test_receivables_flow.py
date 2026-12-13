"""Независимая приёмка поступлений, авансов и приёмки работ (ТЗ §19, канон §9.1, решения №3, №5).

TEST_PLAN: T-01 (поступление от заказчика → 1005), T-25 (аванс заказчика), T-50 (нет двойного учёта).
"""

from decimal import Decimal as D

import pytest

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _receipt(flow, amount, kind="ADVANCE", account="onhand", expect=None, **extra):
    body = {"contract_id": str(flow.w["contract"].pk), "kind": kind, "amount": amount,
            "money_account_id": str(flow.w[account].pk), **extra}
    if expect is not None:
        return flow.call("CEO", "POST", "/customer-receipts", body, expect=expect)
    return flow.ok("CEO", "POST", "/customer-receipts", body)


def _accept(flow, amount, expect=None):
    body = {"contract_id": str(flow.w["contract"].pk), "amount": amount}
    if expect is not None:
        return flow.call("CEO", "POST", "/work-acceptances", body, expect=expect)
    return flow.ok("CEO", "POST", "/work-acceptances", body)


def _position(flow):
    row = flow.ok("CEO", "GET", "/receivables")["results"][0]
    return {k: D(v) for k, v in row.items() if k in (
        "contract_amount", "advances_received", "accepted", "advance_offset", "paid_for_accepted_work",
        "advance_balance", "receivable", "remaining_contract_value")}


def test_cash_from_customer_lands_on_1005_and_advance_is_not_revenue(flow):
    """T-01, T-25: наличные заказчика — Дт 1005 / Кт 2020; выручки нет; проводка конфиденциальна."""
    from apps.ledger.models import EntryLine, JournalEntry

    onhand = flow.account_balance("onhand")
    out = _receipt(flow, "6000.00")
    assert out["method"] == "CASH" and out["advance"] == "6000.00" and out["paid_for_accepted_work"] == "0.00"
    assert flow.account_balance("onhand") == onhand + D("6000.00")
    assert flow.bal("2020") == D("-6000.00")
    assert flow.bal("4010") == 0 and flow.bal("4020") == 0, "аванс не является доходом"
    assert flow.bal("1200") == 0
    line = EntryLine.unscoped.filter(company_id=flow.company.pk, account_code="2020").latest("id")
    entry = JournalEntry.unscoped.get(pk=line.entry_id)
    assert entry.is_confidential, "проводка, затрагивающая 1005, должна быть конфиденциальна целиком"
    assert all(ln.is_confidential for ln in EntryLine.unscoped.filter(entry_id=entry.pk))
    p = _position(flow)
    assert p["advances_received"] == D("6000.00") and p["receivable"] == 0
    # ТЗ §19: неоплаченная стоимость договора — не просроченная дебиторка
    assert p["remaining_contract_value"] == D("10000.00")


def test_cash_cannot_go_to_office_cash_or_home_cash_directly(flow):
    """Канон §9.1: наличные от заказчика принимает директор на 1005; безнал — на банк."""
    for account in ("office", "home", "adv"):
        _receipt(flow, "100.00", account=account, expect=(404, 422))
    assert flow.bal("2020") == 0
    out = _receipt(flow, "100.00", account="bank")
    assert out["method"] in ("BANK", "NONCASH", "TRANSFER", "BANK_TRANSFER")


def test_revenue_only_from_work_acceptance_with_automatic_advance_offset(flow):
    """Решение №3: выручка 4010 — только приёмка работ; аванс зачитывается автоматически."""
    _receipt(flow, "6000.00")
    first = _accept(flow, "4000.00")
    assert first["advance_offset"] == "4000.00" and first["to_pay"] == "0.00"
    assert flow.bal("4010") == D("-4000.00")
    assert flow.bal("2020") == D("-2000.00") and flow.bal("1200") == 0
    second = _accept(flow, "5000.00")
    assert second["advance_offset"] == "2000.00" and second["to_pay"] == "3000.00"
    assert flow.bal("4010") == D("-9000.00") and flow.bal("2020") == 0 and flow.bal("1200") == D("3000.00")
    p = _position(flow)
    assert (p["accepted"], p["advance_offset"], p["advance_balance"], p["receivable"]) == (
        D("9000.00"), D("6000.00"), D("0.00"), D("3000.00"))
    assert p["remaining_contract_value"] == D("1000.00")
    # оплата принятых работ гасит дебиторку и не создаёт ни выручки, ни аванса
    # решение №82 (вариант В): при открытой дебиторке распределение задаёт только CEO, автоматики нет
    _receipt(flow, "3000.00", kind="FINAL", account="bank", expect=422)
    out = _receipt(flow, "3000.00", kind="FINAL", account="bank", allocations=[
        {"target": "RECEIVABLE", "contract_id": str(flow.w["contract"].pk), "amount": "3000.00"}])
    assert out["paid_for_accepted_work"] == "3000.00" and out["advance"] == "0.00"
    assert flow.bal("1200") == 0 and flow.bal("2020") == 0 and flow.bal("4010") == D("-9000.00")
    # T-50: деньги получены 9000, выручка 9000 — ничего не посчитано дважды
    assert _position(flow)["receivable"] == 0
    expected_ops = {
        'ADVANCE_OFFSET': 2,
        'CUST_ADVANCE': 1,
        'CUST_PAYMENT': 1,
        'OPENING_PROVISIONAL': 6,
        'REVENUE_ACCEPT': 2,
    }
    assert book_is_balanced(flow.company, expect=expected_ops)


def test_acceptance_cannot_exceed_contract_and_refund_cannot_exceed_advance(flow):
    _receipt(flow, "1000.00")
    _accept(flow, "10000.01", expect=422)
    assert flow.bal("4010") == 0
    body = {"contract_id": str(flow.w["contract"].pk), "amount": "1000.01",
            "money_account_id": str(flow.w["onhand"].pk), "reason": "расторжение"}
    flow.call("CEO", "POST", "/customer-refunds", body, expect=422)
    flow.call("CEO", "POST", "/customer-refunds", {**body, "amount": "400.00", "reason": ""}, expect=(400, 422))
    onhand = flow.account_balance("onhand")
    flow.ok("CEO", "POST", "/customer-refunds", {**body, "amount": "400.00"})
    assert flow.bal("2020") == D("-600.00") and flow.account_balance("onhand") == onhand - D("400.00")
    assert flow.bal("4010") == 0 and sum(flow.bal(c) for c in ("5010", "6010")) == 0  # возврат аванса — не расход


def test_receipt_idempotent_by_key(flow):
    body = {"contract_id": str(flow.w["contract"].pk), "kind": "ADVANCE", "amount": "500.00",
            "money_account_id": str(flow.w["onhand"].pk)}
    a = flow.call("CEO", "POST", "/customer-receipts", body, idem="rcpt-1")
    b = flow.call("CEO", "POST", "/customer-receipts", body, idem="rcpt-1")
    assert a.status_code == 201 and b.status_code in (200, 201) and a.json()["id"] == b.json()["id"]
    assert flow.bal("2020") == D("-500.00")


@pytest.mark.parametrize("role", NON_CEO)
def test_receivables_do_not_exist_for_non_ceo(flow, role):
    """ТЗ §10: поступления от заказчиков регистрирует и видит только директор."""
    rcpt = _receipt(flow, "6000.00")
    acc = _accept(flow, "1000.00")
    contract = str(flow.w["contract"].pk)
    probes = [
        ("GET", "/customer-receipts", None), ("GET", f"/customer-receipts/{rcpt['id']}", None),
        ("GET", "/work-acceptances", None), ("GET", f"/work-acceptances/{acc['id']}", None),
        ("GET", "/receivables", None),
        ("POST", "/customer-receipts", {"contract_id": contract, "kind": "ADVANCE", "amount": "1.00",
                                        "money_account_id": str(flow.w["office"].pk)}),
        ("POST", "/work-acceptances", {"contract_id": contract, "amount": "1.00"}),
        ("POST", "/customer-refunds", {"contract_id": contract, "amount": "1.00", "reason": "x",
                                       "money_account_id": str(flow.w["office"].pk)}),
    ]
    for method, path, body in probes:
        resp = flow.call(role, method, path, body)
        assert resp.status_code == 404, (role, method, path, resp.status_code)
        assert "6000" not in resp.content.decode() and "6 000" not in resp.content.decode()
    assert flow.bal("2020") == D("-5000.00")  # ничего не изменилось


def test_receivables_rows_hidden_by_rls_from_other_roles(flow, users):
    """Строки поступлений и приёмок недоступны не-CEO и на уровне БД (RLS под ролью приложения)."""
    from django.db import connection

    from apps.core.rls import rls_context

    _receipt(flow, "6000.00")
    _accept(flow, "1000.00")
    tables = [m._meta.db_table for m in __import__("django").apps.apps.get_app_config("receivables").get_models()]
    assert tables
    company = flow.company
    for role in NON_CEO:
        with rls_context(company.pk, user_id=users[role].pk, role=role), connection.cursor() as cur:
            for table in tables:
                cur.execute(f"SELECT count(*) FROM {table}")  # noqa: S608 — имена таблиц из метаданных моделей
                assert cur.fetchone()[0] == 0, f"{role} читает {table} прямым SQL"
    with rls_context(company.pk, user_id=users["CEO"].pk, role="CEO"), connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM receivables_customer_receipt" if "receivables_customer_receipt" in tables
                    else f"SELECT count(*) FROM {tables[0]}")  # noqa: S608
        assert cur.fetchone()[0] >= 1

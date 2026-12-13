"""Чтение главной книги: селекторы для отчётов и API журнала / плана счетов / ОСВ. Данные вымышленные."""
import datetime as dt
import json

import pytest
from django.db.models import Sum

from apps.core.context import company_context
from apps.ledger import selectors
from apps.ledger.models import EntryLine
from apps.ledger.services import CONFIDENTIAL_NUMBER_BASE, Line, reverse_entry
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import as_user, fund, key, make_accounts, set_fx_limits
from conftest import TEST_TODAY, client_for, make_user

from .helpers import D, post, uid

pytestmark = pytest.mark.django_db
TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
ZERO = D("0.00")
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


@pytest.fixture
def acc(company, users):
    set_fx_limits(company)
    return make_accounts(company, users)


@pytest.fixture
def book(company, ceo, users, acc):
    """Небольшая книга: остатки, расход двух проектов, оплата, передача CEO → касса, конфиденциальное движение."""
    p1, p2, sup, req = uid(), uid(), uid(), uid()
    fund(ceo, acc.office, "1000.00")
    fund(ceo, acc.home, "5000.00")
    fund(ceo, acc.bank, "3000.00")
    with as_user(ceo):
        post(ceo.company, ceo, key="e1", entry_date=TODAY, lines=[
            Line("5010", "DEBIT", D("300.00"), project_id=p1, budget_item="MATERIALS"),
            Line("5010", "DEBIT", D("200.55"), project_id=p2, budget_item="TRANSPORT"),
            Line("2010", "CREDIT", D("500.55"), counterparty_id=sup, payment_request_id=req)])
        treasury.pay_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk, amount=D("120.10"),
            counterparty_id=sup, payment_request_id=req, operation_type="PAY_CASHIER", entry_date=TODAY,
            idempotency_key=key())
        treasury.instant_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home.pk,
                                  to_account_id=acc.onhand.pk, amount=D("700.00"), purpose="тест",
                                  idempotency_key=key())
    return {"p1": p1, "p2": p2, "sup": sup, "req": req}


def line_sum(company, **flt):
    return EntryLine.unscoped.filter(company_id=company.pk, **flt).aggregate(s=Sum("amount_base"))["s"] or ZERO


# ------------------------------------------------------------------ селекторы

def test_chart_with_turnover_equals_line_sums_and_balances(company, ceo, book):
    with as_user(ceo):
        rows = selectors.chart_with_turnover(company.pk, TODAY, TODAY)
    assert sum(r["debit"] for r in rows) == sum(r["credit"] for r in rows) == line_sum(company, side="DEBIT")
    for r in rows:
        assert r["debit"] == line_sum(company, account_code=r["code"], side="DEBIT")
        assert r["credit"] == line_sum(company, account_code=r["code"], side="CREDIT")
        sign = 1 if r["type"] in ("ASSET", "EXPENSE") else -1
        assert r["closing"] == r["opening"] + sign * (r["debit"] - r["credit"])
        assert r["opening"] == ZERO  # до сегодняшнего дня движений нет
    by = {r["code"]: r for r in rows}
    assert by["5010"]["closing"] == D("500.55")
    assert by["1020"]["closing"] == D("879.90")
    tomorrow = TODAY + dt.timedelta(days=1)
    with as_user(ceo):
        later = {r["code"]: r for r in selectors.chart_with_turnover(company.pk, tomorrow, tomorrow)}
    assert later["1020"]["opening"] == later["1020"]["closing"] == D("879.90")
    assert later["1020"]["debit"] == ZERO


def test_turnover_by_analytic_sums_to_account_turnover(company, ceo, book):
    with as_user(ceo):
        rows = selectors.turnover_by(company.pk, "5010", TODAY, TODAY, "project_id")
        total = selectors.turnover(company.pk, "5010", TODAY, TODAY)
        by_item = selectors.turnover_by(company.pk, "5010", None, None, "budget_item", project_id=book["p1"])
    assert {r["key"]: r["net"] for r in rows} == {book["p1"]: D("300.00"), book["p2"]: D("200.55")}
    assert sum(r["debit"] for r in rows) == total["debit"].amount_base == line_sum(
        company, account_code="5010", side="DEBIT")
    assert by_item == [{"key": "MATERIALS", "debit": D("300.00"), "credit": ZERO, "net": D("300.00")}]
    with as_user(ceo), pytest.raises(ValueError):
        selectors.turnover_by(company.pk, "5010", None, None, "description")


def test_money_flow_matches_money_lines_and_carries_correspondence(company, ceo, book):
    with as_user(ceo):
        flow = selectors.money_flow(company.pk, TODAY, TODAY)
    for code in ("1005", "1010", "1020", "1030"):
        rows = [r for r in flow if r["account_code"] == code]
        assert sum(r["inflow_base"] for r in rows) == line_sum(company, account_code=code, side="DEBIT")
        assert sum(r["outflow_base"] for r in rows) == line_sum(company, account_code=code, side="CREDIT")
    payment = [r for r in flow if r["operation_type"] == "PAY_CASHIER"]
    assert [(r["account_code"], r["corr_account_code"], r["outflow"]) for r in payment] == [
        ("1020", "1210", D("120.10"))]
    internal = {(r["account_code"], r["corr_account_code"]) for r in flow if r["corr_account_code"] in ("1005", "1010")}
    assert internal == {("1005", "1010"), ("1010", "1005")}  # внутреннее перемещение видно обеими сторонами


def test_money_flow_splits_one_money_line_between_correspondents_exactly(company, ceo, acc):
    fund(ceo, acc.bank, "1000.00")
    cust, proj = uid(), uid()
    with as_user(ceo):
        post(company, ceo, op="CUST_PAYMENT", entry_date=TODAY, lines=[
            Line("1030", "DEBIT", D("100.01"), money_account_id=acc.bank.pk),
            Line("1200", "CREDIT", D("33.34"), counterparty_id=cust, project_id=proj),
            Line("2020", "CREDIT", D("66.67"), counterparty_id=cust, project_id=proj)])
        rows = [r for r in selectors.money_flow(company.pk, TODAY, TODAY) if r["operation_type"] == "CUST_PAYMENT"]
    assert {r["corr_account_code"]: r["inflow"] for r in rows} == {"1200": D("33.34"), "2020": D("66.67")}
    assert sum(r["inflow_base"] for r in rows) == D("100.01")


def test_selectors_hide_confidential_from_non_ceo(company, ceo, users, book):
    cashier = users["CASHIER"]
    with as_user(cashier):
        codes = {r["code"] for r in selectors.chart_with_turnover(company.pk, TODAY, TODAY)}
        flow = selectors.money_flow(company.pk, TODAY, TODAY)
        entries = list(selectors.journal(company.pk))
    assert not codes & {"1005", "1010", "2050", "2060", "3010"}
    assert not [r for r in flow if r["account_code"] in ("1005", "1010") or r["corr_account_code"] in ("1005", "1010")]
    assert entries and not [e for e in entries if e.is_confidential]


def test_account_lines_drill_down_equals_turnover_and_pages(company, ceo, book):
    with as_user(ceo):
        full = selectors.account_lines(company.pk, "5010", TODAY, TODAY)
        by_project = selectors.account_lines(company.pk, "5010", None, None, project_id=book["p2"])
        page = selectors.account_lines(company.pk, "5010", TODAY, TODAY, limit=1, offset=1)
        total = selectors.turnover(company.pk, "5010", TODAY, TODAY)
    assert full["total"] == 2 and len(full["rows"]) == 2
    assert full["debit"] == total["debit"].amount_base == line_sum(company, account_code="5010", side="DEBIT")
    assert sum(r["signed_base"] for r in full["rows"]) == full["net"] == D("500.55")
    assert [r["amount_base"] for r in by_project["rows"]] == [D("200.55")]
    row = by_project["rows"][0]
    assert row["project_id"] == book["p2"] and row["budget_item"] == "TRANSPORT"
    assert row["operation_type"] == "EXPENSE_RECOGNIZE" and row["entry_number"] and row["side"] == "DEBIT"
    # страница не меняет итогов: суммы считаются по всему отбору
    assert len(page["rows"]) == 1 and page["total"] == 2 and page["net"] == D("500.55")
    # кредитовый счёт: знак естественный
    with as_user(ceo):
        ap = selectors.account_lines(company.pk, "2010", TODAY, TODAY, payment_request_id=book["req"])
    assert ap["net"] == D("500.55") and ap["rows"][0]["signed_base"] == D("500.55")
    with as_user(ceo), pytest.raises(ValueError):
        selectors.account_lines(company.pk, "5010", None, None, description="x")


def test_account_lines_hide_confidential_from_non_ceo(company, ceo, users, book):
    with as_user(users["CASHIER"]):
        hidden = selectors.account_lines(company.pk, "1010", None, None)
        office = selectors.account_lines(company.pk, "1020", None, None)
    assert hidden == {"total": 0, "debit": ZERO, "credit": ZERO, "net": ZERO, "rows": []}
    with as_user(ceo):
        office_ceo = selectors.account_lines(company.pk, "1020", None, None)
        home = selectors.account_lines(company.pk, "1010", None, None)
    assert home["total"] > 0
    # кассир не видит строк своей кассы из конфиденциальных проводок, CEO видит все
    assert office["total"] <= office_ceo["total"]
    assert all(r["entry_id"] in {x["entry_id"] for x in office_ceo["rows"]} for r in office["rows"])


def test_excluded_operation_types_leave_period_pnl_without_year_close(company, ceo, book):
    """Проводка закрытия года, попавшая в период, не должна входить в P&L периода."""
    with as_user(ceo):
        post(company, ceo, op="YEAR_CLOSE", entry_date=TODAY, lines=[
            Line("3020", "DEBIT", D("500.55")),
            Line("5010", "CREDIT", D("300.00"), project_id=book["p1"], budget_item="MATERIALS"),
            Line("5010", "CREDIT", D("200.55"), project_id=book["p2"], budget_item="TRANSPORT")])
        raw = selectors.turnover(company.pk, "5010", TODAY, TODAY)
        clean = selectors.turnover(company.pk, "5010", TODAY, TODAY, exclude_operation_types=("YEAR_CLOSE",))
        chart = {r["code"]: r for r in selectors.chart_with_turnover(
            company.pk, TODAY, TODAY, exclude_operation_types=("YEAR_CLOSE",))}
        by = selectors.turnover_by(company.pk, "5010", TODAY, TODAY, "project_id",
                                   exclude_operation_types=("YEAR_CLOSE",))
        lines = selectors.account_lines(company.pk, "5010", TODAY, TODAY, exclude_operation_types=("YEAR_CLOSE",))
        balance = selectors.account_balance(company.pk, "5010")
    assert raw["credit"].amount_base == D("500.55") and clean["credit"].amount_base == ZERO
    assert clean["debit"].amount_base == D("500.55")
    assert chart["5010"]["debit"] == D("500.55") and chart["5010"]["credit"] == ZERO
    assert sum(r["net"] for r in by) == lines["net"] == D("500.55")
    assert all(r["operation_type"] != "YEAR_CLOSE" for r in lines["rows"])
    assert balance.amount_base == ZERO  # сальдо счёта исключение не затрагивает


# ------------------------------------------------------------------ API

def get(client, url):
    return client.get(f"/api/v1/{url}")


def test_journal_api_ceo_only_and_filters(company, ceo, users, book, api_client_for):
    ceo_client = api_client_for("CEO")
    for role in ROLES[1:]:
        client = api_client_for(role)
        for url in ("journal-entries", "chart-of-accounts", f"trial-balance?date_from={TODAY}&date_to={TODAY}"):
            assert get(client, url).status_code == 404, (role, url)
    everything = get(ceo_client, "journal-entries").json()["results"]
    assert len(everything) == 6
    by_request = get(ceo_client, f"journal-entries?payment_request_id={book['req']}").json()["results"]
    assert sorted(e["operation_type"] for e in by_request) == ["EXPENSE_RECOGNIZE", "PAY_CASHIER"]
    by_project = get(ceo_client, f"journal-entries?project_id={book['p2']}").json()["results"]
    assert [e["operation_type"] for e in by_project] == ["EXPENSE_RECOGNIZE"]
    assert len(get(ceo_client, "journal-entries?account=1005").json()["results"]) == 1
    assert get(ceo_client, "journal-entries?operation_type=PAY_CASHIER").json()["results"][0]["source_type"] == (
        "payment_request")
    past = TODAY - dt.timedelta(days=1)
    assert get(ceo_client, f"journal-entries?date_to={past}").json()["results"] == []
    assert get(ceo_client, "journal-entries?date_from=вчера").status_code == 400


def test_journal_entry_card_with_lines_and_reversal_link(company, ceo, users, book, api_client_for, other_company):
    with as_user(ceo):
        entry = post(company, ceo, key="rev-me", op="OPENING_PROVISIONAL", entry_date=TODAY, lines=[
            Line("1200", "DEBIT", D("10.00"), counterparty_id=uid(), project_id=uid()),
            Line("3090", "CREDIT", D("10.00"))])
        reversal = reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk, adjustment_id=None,
                                 idempotency_key="rev-1", reason="тест")
    client = api_client_for("CEO")
    card = get(client, f"journal-entries/{entry.pk}").json()
    assert card["status"] == "REVERSED" and card["reversed_by_id"] == str(reversal.pk)
    assert [(ln["account"], ln["side"], ln["amount"]) for ln in card["lines"]] == [
        ("1200", "DEBIT", "10.00"), ("3090", "CREDIT", "10.00")]
    assert card["total_debit_base"] == card["total_credit_base"] == "10.00"
    assert get(client, f"journal-entries/{reversal.pk}").json()["reversal_of_id"] == str(entry.pk)
    assert get(client, f"journal-entries/{uid()}").status_code == 404
    assert get(api_client_for("ACCOUNTANT"), f"journal-entries/{entry.pk}").status_code == 404
    raw = json.dumps(card)
    assert "." in card["lines"][0]["amount"] and "e+" not in raw.lower()  # суммы строками, не float


def test_chart_and_trial_balance_api(company, ceo, book, api_client_for):
    client = api_client_for("CEO")
    chart = {r["code"]: r for r in get(client, "chart-of-accounts").json()["results"]}
    assert chart["1005"]["balance"] == "700.00" and chart["1010"]["balance"] == "4300.00"
    assert chart["5010"]["balance"] == "500.55"
    past = TODAY - dt.timedelta(days=1)
    assert {r["balance"] for r in get(client, f"chart-of-accounts?on_date={past}").json()["results"]} == {"0.00"}
    tb = get(client, f"trial-balance?date_from={TODAY}&date_to={TODAY}").json()
    assert tb["total_debit"] == tb["total_credit"]
    assert {r["code"]: r["closing"] for r in tb["results"]}["1020"] == "879.90"
    assert get(client, f"trial-balance?date_from={TODAY}&date_to={past}").status_code == 400
    assert get(client, "trial-balance").status_code == 400


def test_other_company_sees_nothing(company, ceo, book, other_company):
    stranger = make_user(other_company, "CEO")
    client = client_for(stranger)
    assert get(client, "journal-entries").json()["results"] == []
    with company_context(other_company.pk, stranger.pk, "CEO"):
        assert selectors.money_flow(other_company.pk, TODAY, TODAY) == []


# --- явный признак конфиденциальности проводки (зарплата конфиденциального сотрудника и т. п.) ----------------

def _hidden_payroll(company, ceo, *, flag=True, k=None):
    from apps.ledger.services import post_entry

    emp = uid()
    return post_entry(
        company_id=company.pk, actor_id=ceo.pk, operation_type="PAYROLL_ACCRUE_OFFICE", entry_date=TODAY,
        idempotency_key=k or key(), is_confidential=flag,
        lines=[Line("6020", "DEBIT", D("7777.77"), employee_id=emp, expense_category_id=uid()),
               Line("2030", "CREDIT", D("7777.77"), employee_id=emp)])


def test_explicitly_confidential_entry_is_hidden_from_non_ceo_everywhere(company, ceo, users, book, api_client_for):
    with as_user(ceo):
        open_entry = _hidden_payroll(company, ceo, flag=False)
        entry = _hidden_payroll(company, ceo)
        ceo_turn = selectors.turnover(company.pk, "6020", TODAY, TODAY)["debit"].amount_base
        ceo_lines = selectors.account_lines(company.pk, "6020", TODAY, TODAY)
        ceo_count = selectors.journal(company.pk, account_code="6020").count()
    assert entry.is_confidential and not open_entry.is_confidential
    assert set(EntryLine.unscoped.filter(entry=entry).values_list("is_confidential", flat=True)) == {True}
    # номер — из отдельного ряда: открытая нумерация не выдаёт существование скрытой проводки
    assert entry.number >= CONFIDENTIAL_NUMBER_BASE > open_entry.number
    assert ceo_turn == D("15555.54") and ceo_lines["total"] == 2 and ceo_count == 2
    for role in ROLES[1:]:
        with as_user(users[role]):
            assert selectors.turnover(company.pk, "6020", TODAY, TODAY)["debit"].amount_base == D("7777.77")
            assert selectors.account_balance(company.pk, "2030").amount_base == D("7777.77")
            lines = selectors.account_lines(company.pk, "6020", TODAY, TODAY)
            assert lines["total"] == 1 and lines["debit"] == D("7777.77")
            assert [r["entry_id"] for r in lines["rows"]] == [open_entry.pk]
            ids = set(selectors.journal(company.pk).values_list("pk", flat=True))
            assert open_entry.pk in ids and entry.pk not in ids
            assert selectors.journal(company.pk, account_code="6020").count() == 1
            assert selectors.entry_with_lines(company.pk, entry.pk) is None
            chart = {r["code"]: r for r in selectors.chart_with_turnover(company.pk, TODAY, TODAY)}
            assert chart["6020"]["debit"] == D("7777.77")
            by = selectors.turnover_by(company.pk, "6020", TODAY, TODAY, "employee_id")
            assert sum(r["debit"] for r in by) == D("7777.77")
        assert get(api_client_for(role), f"journal-entries/{entry.pk}").status_code == 404
    assert get(api_client_for("CEO"), f"journal-entries/{entry.pk}").status_code == 200


def test_reversal_inherits_explicit_confidentiality_and_flag_cannot_unhide(company, ceo, users, acc):
    from apps.adjustments.testing import approved_adjustment

    with as_user(ceo):
        entry = _hidden_payroll(company, ceo)
        reversal = reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk,
                                 adjustment_id=approved_adjustment(company, ceo, target_id=entry.pk),
                                 idempotency_key=key(), reason="тест")
        # счёт 1010: признак по умолчанию (False) скрытость не снимает
        home = post(company, ceo, op="OPENING_PROVISIONAL", entry_date=TODAY, lines=[
            Line("1010", "DEBIT", D("10.00"), money_account_id=acc.home.pk), Line("3090", "CREDIT", D("10.00"))])
    assert reversal.is_confidential and reversal.number >= CONFIDENTIAL_NUMBER_BASE
    assert home.is_confidential
    with as_user(users["ACCOUNTANT"]):
        assert selectors.account_balance(company.pk, "6020").amount_base == ZERO
        assert not selectors.journal(company.pk).filter(pk__in=[entry.pk, reversal.pk, home.pk]).exists()


def test_treasury_payout_and_receipt_pass_confidentiality_through(company, ceo, users, acc):
    """Выплата зарплаты конфиденциального сотрудника из офисной кассы не видна кассиру даже в своей кассе."""
    fund(ceo, acc.office, "1000.00")
    emp = uid()
    with as_user(ceo):
        paid = treasury.pay_out_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk, amount=D("300.00"),
            debit_line=Line("2030", "DEBIT", D("300.00"), employee_id=emp), operation_type="PAYROLL_PAY",
            entry_date=TODAY, idempotency_key=key(), approved_by_id=ceo.pk, is_confidential=True)
        got = treasury.receive_to_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk, amount=D("50.00"),
            credit_line=Line("4020", "CREDIT", D("50.00")), operation_type="OTHER_INCOME", entry_date=TODAY,
            idempotency_key=key(), is_confidential=True)
    assert paid.is_confidential and got.is_confidential
    with as_user(users["CASHIER"]):
        lines = selectors.account_lines(company.pk, "1020", None, None)
        assert not {paid.pk, got.pk} & {r["entry_id"] for r in lines["rows"]}
        assert not selectors.journal(company.pk).filter(pk__in=[paid.pk, got.pk]).exists()

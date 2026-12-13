"""Закрытие периодов (ТЗ §27, сценарии T-20, T-21): чек-лист, блокировки, переоткрытие только директором."""
import datetime as dt
import uuid

import pytest

from apps.adjustments import services as adjustments
from apps.ledger.exceptions import LedgerError, PeriodCloseBlocked, PeriodClosed
from apps.ledger.models import FiscalPeriod
from apps.ledger.services import close_check, close_period, reopen_period
from apps.ledger.tests.helpers import D, post, simple_lines
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import acc, as_user, fund, key  # noqa: F401

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
MONTH = TODAY.replace(day=1)
PREV = (MONTH - dt.timedelta(days=1)).replace(day=1)  # прошлый месяц — уже завершился


def codes(company, start=PREV, period_type="MONTH"):
    return {i.code: i for i in close_check(company_id=company.pk, period_type=period_type, start_date=start)}


def close(user, start=PREV, period_type="MONTH"):
    with as_user(user):
        return close_period(company_id=user.company_id, actor_id=user.pk, period_type=period_type, start_date=start)


def test_t20_month_close_blocks_on_checklist_and_then_closes(company, ceo, users, acc):  # noqa: F811
    cashier, day = users["CASHIER"], PREV.replace(day=5)
    with as_user(ceo):  # движение по офисной кассе в прошлом месяце, сверки нет
        treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.office.pk,
                                     amount=D("1000.00"), entry_date=day, idempotency_key=key())
        assert codes(company)["cash_days_unreconciled"].blocking is True
    with pytest.raises(PeriodCloseBlocked) as exc:
        close(ceo)
    assert [i["code"] for i in exc.value.details["issues"]] == ["cash_days_unreconciled"]
    assert not FiscalPeriod.unscoped.filter(company=company, period_type="MONTH").exists()
    with as_user(cashier):  # кассир сверил день с расхождением — закрытие всё ещё заблокировано
        rec = treasury.reconcile_cash(company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk,
                                      day=day, actual=D("990.00"), idempotency_key=key())
        adj = adjustments.request_adjustment(company_id=company.pk, actor_id=cashier.pk, reason="Недостача 10",
                                             target_type="cash_reconciliation", target_id=rec.pk,
                                             idempotency_key=key())
    with as_user(ceo):
        found = codes(company)
        assert {"cash_discrepancies", "adjustments_pending"} <= set(found) and "cash_days_unreconciled" not in found
        adjustments.approve_adjustment(company_id=company.pk, actor_id=ceo.pk, adjustment_id=adj.pk)
        assert not [i for i in codes(company).values() if i.blocking]
    period = close(ceo)
    assert (period.status, period.end_date, period.closed_by_id) == ("CLOSED", MONTH - dt.timedelta(days=1), ceo.pk)
    assert close(ceo).pk == period.pk  # повторное закрытие — без изменений
    with as_user(ceo), pytest.raises(PeriodClosed):  # проводка в закрытом месяце невозможна
        post(company, ceo, simple_lines(), entry_date=day)


def test_unconfirmed_transfer_blocks_and_accountable_is_shown_not_blocking(company, ceo, users, acc):  # noqa: F811
    accountant = users["ACCOUNTANT"]
    fund(ceo, acc.office, "1000.00")
    with as_user(users["CASHIER"]):
        cashier = users["CASHIER"]
        t = treasury.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                     to_account_id=acc.adv.pk, amount=D("300.00"), purpose="Под отчёт",
                                     kind="ADVANCE_ISSUE", payment_request_id=uuid.uuid4(), idempotency_key=key())
        treasury.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=key())
    with as_user(ceo):
        found = codes(company, MONTH)
        assert found["transfers_unconfirmed"].blocking and found["transfers_unconfirmed"].count == 1
    with as_user(accountant):
        treasury.confirm_transfer(company_id=company.pk, actor_id=accountant.pk, transfer_id=t.pk,
                                  received_amount=D("300.00"), idempotency_key=key())
    with as_user(ceo):
        found = codes(company, MONTH)
        assert "transfers_unconfirmed" not in found
        assert (found["accountable_balances"].blocking, found["accountable_balances"].count) == (False, 1)


def test_close_rules_and_reopen_only_ceo_with_reason(company, ceo, users):
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        with pytest.raises(LedgerError):
            close(users[role])
        with as_user(users[role]), pytest.raises(LedgerError):
            close_check(company_id=company.pk, period_type="MONTH", start_date=PREV)
    with pytest.raises(LedgerError):  # текущий месяц ещё не завершился
        close(ceo, MONTH)
    with pytest.raises(LedgerError):  # месяц начинается с первого числа
        close(ceo, PREV.replace(day=2))
    with as_user(ceo), pytest.raises(LedgerError):
        close_period(company_id=company.pk, actor_id=ceo.pk, period_type="MONTH", start_date=PREV,
                     end_date=PREV.replace(day=20))
    period = close(ceo)
    with as_user(users["ACCOUNTANT"]), pytest.raises(LedgerError):
        reopen_period(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, period_id=period.pk, reason="надо")
    with as_user(ceo):
        with pytest.raises(LedgerError):
            reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="  ")
        period = reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=period.pk, reason="Пропущен акт")
        assert (period.status, period.reopened_by_id, period.reopen_reason) == ("REOPENED", ceo.pk, "Пропущен акт")
        post(company, ceo, simple_lines(), entry_date=PREV)  # период снова открыт
    assert close(ceo).status == "CLOSED"


def test_t21_year_requires_all_months_and_protects_them(company, ceo, users):
    year = dt.date(2025, 1, 1)
    with pytest.raises(PeriodCloseBlocked) as exc:
        close(ceo, year, "YEAR")
    assert exc.value.details["issues"][0]["code"] == "months_not_closed"
    assert exc.value.details["issues"][0]["count"] == 12
    months = [close(ceo, dt.date(2025, m, 1)) for m in range(1, 13)]
    closed_year = close(ceo, year, "YEAR")
    assert (closed_year.status, closed_year.end_date) == ("CLOSED", dt.date(2025, 12, 31))
    with as_user(ceo):
        with pytest.raises(LedgerError):  # месяц закрытого года нельзя открыть, пока закрыт год
            reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=months[5].pk, reason="исправление")
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=closed_year.pk, reason="исправление")
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=months[5].pk, reason="исправление")
    with pytest.raises(PeriodCloseBlocked):  # год снова не закрыть, пока месяц открыт
        close(ceo, year, "YEAR")


def test_periods_api(company, ceo, users, api_client_for):
    url, body = "/api/v1/periods", {"type": "MONTH", "start": str(PREV)}
    head = {"Idempotency-Key": str(uuid.uuid4())}
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        c = api_client_for(role)
        assert c.get(url).status_code == 404
        assert c.get(f"{url}/close-check", body).status_code == 404
        assert c.post(f"{url}/close", body, format="json", headers=head).status_code == 404
        assert c.get("/api/v1/history/opening-source").status_code == 404
    stale = api_client_for("CEO", fresh_mfa=False)
    r = stale.post(f"{url}/close", body, format="json", headers=head)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_step_up_required"
    c = api_client_for("CEO")
    assert c.get(f"{url}/close-check", body).json() == {"can_close": True, "issues": []}
    r = c.post(f"{url}/close", body, format="json", headers=head)
    assert r.status_code == 200 and r.json()["status"] == "CLOSED"
    pid = r.json()["id"]
    assert [p["id"] for p in c.get(url, {"type": "MONTH"}).json()["results"]] == [pid]
    assert c.post(f"{url}/{pid}/reopen", {"reason": ""}, format="json").status_code == 400
    assert stale.post(f"{url}/{pid}/reopen", {"reason": "x"}, format="json").status_code == 403
    r = c.post(f"{url}/{pid}/reopen", {"reason": "Пропущен документ"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "REOPENED"
    state = c.get("/api/v1/history/opening-source").json()
    assert state["invariant_ok"] is True and state["mode"] is None

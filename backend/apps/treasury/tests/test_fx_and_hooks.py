"""Переоценка валютных статей (4031/6051), курсы, слушатели передач, выплата со счёта, сводка, Idempotent-Replay.
Данные вымышленные."""
import datetime as dt
import json
import uuid

import pytest

from apps.core.models import FxRate
from apps.ledger import selectors as ledger_selectors
from apps.ledger.exceptions import InvalidLine, LedgerError
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, post_entry
from apps.treasury import fx, hooks, selectors, services
from apps.treasury.exceptions import Forbidden, FxLimitExceeded, FxRateRequired, NbtNotConfigured, TreasuryError
from apps.treasury.models import FxRevaluation

from .conftest import D, as_user, bal, fund, key, set_fx_limits

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
CUSTOMER, PROJECT, SUPPLIER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def rate(ceo, value, on=TODAY, currency="USD"):
    with as_user(ceo):
        return fx.record_rate(company_id=ceo.company_id, actor_id=ceo.pk, currency=currency, rate=D(value),
                              rate_date=on)


def revalue(ceo, as_of=TODAY, k=None, **kw):
    with as_user(ceo):
        return fx.revalue(company_id=ceo.company_id, actor_id=ceo.pk, as_of=as_of, idempotency_key=k or key(), **kw)


def tb_balanced(company):
    tb = ledger_selectors.trial_balance(company.pk)
    return sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)


# ---------------------------------------------------------------- курсы

def test_rates_are_append_only_and_ceo_only(company, ceo, users):
    first = rate(ceo, "10.50000000", TODAY - dt.timedelta(days=2))
    second = rate(ceo, "10.90000000", TODAY)
    assert fx.rate_row(company.pk, "USD", TODAY - dt.timedelta(days=1)).pk == first.pk
    assert fx.rate_row(company.pk, "USD", TODAY).pk == second.pk
    assert services.get_rate(company.pk, "USD", TODAY) == D("10.90000000")
    fixed = rate(ceo, "10.95000000", TODAY)  # исправление — новая запись, старая остаётся
    assert fx.rate_row(company.pk, "USD", TODAY).pk == fixed.pk
    assert FxRate.unscoped.filter(company=company).count() == 3
    with as_user(users["ACCOUNTANT"]), pytest.raises(Forbidden):
        fx.record_rate(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, currency="USD", rate=D("1"),
                       rate_date=TODAY)
    with as_user(ceo):
        for bad in ({"rate": D("0")}, {"rate": D("-1")}, {"rate": 10.5}, {"rate": D("1.123456789")},
                    {"currency": "TJS"}, {"currency": "XXX"}, {"rate_date": TODAY + dt.timedelta(days=1)}):
            args = {"currency": "USD", "rate": D("11"), "rate_date": TODAY, **bad}
            with pytest.raises(LedgerError):
                fx.record_rate(company_id=company.pk, actor_id=ceo.pk, **args)
        with pytest.raises(NbtNotConfigured):  # каркас загрузчика: без настройки сети не трогает
            fx.sync_nbt_rates(company_id=company.pk, actor_id=ceo.pk, on_date=TODAY)


def test_nbt_loader_hook_records_rate_once(company, ceo, users):
    class Fake(fx.NbtRateLoader):
        def fetch(self, currency, on_date):
            return D("10.91230000")

    fx.set_nbt_loader(Fake())
    try:
        with as_user(ceo):
            rows = fx.sync_nbt_rates(company_id=company.pk, actor_id=ceo.pk, on_date=TODAY, currencies=["USD"])
            again = fx.sync_nbt_rates(company_id=company.pk, actor_id=ceo.pk, on_date=TODAY, currencies=["USD"])
    finally:
        fx.set_nbt_loader(fx.NbtRateLoader())
    assert (rows[0].source, rows[0].rate, again[0].pk) == ("NBT", D("10.91230000"), rows[0].pk)


# ---------------------------------------------------------------- переоценка

def test_revaluation_gain_then_loss_changes_carrying_value_only(company, ceo, users, acc):
    fund(ceo, acc.home_usd, "100.00", fx_rate=D("10.00"))  # 100 USD по 10 = 1000 TJS
    assert bal(acc.home_usd, base=True) == D("1000.00")
    with as_user(ceo), pytest.raises(FxRateRequired):
        fx.revaluation_preview(company_id=company.pk, as_of=TODAY)
    rate(ceo, "10.90")
    with as_user(ceo):
        preview = fx.revaluation_preview(company_id=company.pk, as_of=TODAY)
    assert [(p["account_code"], p["amount"], p["base"], p["base_after"], p["delta"]) for p in preview] == [
        ("1010", D("100.00"), D("1000.00"), D("1090.00"), D("90.00"))]
    k = key()
    rev = revalue(ceo, k=k)
    assert len(rev) == 1 and (rev[0].gain_total, rev[0].loss_total, rev[0].rate) == (D("90.00"), D("0.00"), D("10.9"))
    assert revalue(ceo, k=k)[0].pk == rev[0].pk  # повтор с тем же ключом — без второй проводки
    entry = JournalEntry.unscoped.get(company=company, operation_type="FX_REVAL_GAIN")
    lines = {ln.account_code: ln for ln in EntryLine.unscoped.filter(entry=entry)}
    assert (lines["1010"].amount, lines["1010"].amount_base, lines["1010"].side) == (D("0.00"), D("90.00"), "DEBIT")
    assert (lines["4031"].amount_base, lines["4031"].side) == (D("90.00"), "CREDIT")
    assert entry.is_confidential  # статья — домашняя касса: проводка скрыта целиком
    assert (bal(acc.home_usd), bal(acc.home_usd, base=True)) == (D("100.00"), D("1090.00"))  # валюта не изменилась
    assert revalue(ceo)[0].items[0]["delta"] == "0.00"  # повторная переоценка по тому же курсу ничего не проводит
    assert JournalEntry.unscoped.filter(company=company, operation_type__startswith="FX_REVAL").count() == 1

    rate(ceo, "10.40")
    loss = revalue(ceo)[0]
    assert (loss.gain_total, loss.loss_total) == (D("0.00"), D("50.00"))
    assert bal(acc.home_usd, base=True) == D("1040.00")
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "4031").amount_base == D("90.00")
        assert ledger_selectors.account_balance(company.pk, "6051").amount_base == D("50.00")
        assert ledger_selectors.account_balance(company.pk, "4030").amount_base == D("0.00")  # реализованных нет
        assert tb_balanced(company)
    # Переоценка не сторнируется: последующий реализованный результат считается от новой стоимости (1040).
    fund(ceo, acc.home, "0.01")
    with as_user(ceo):
        x = services.exchange_currency(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home_usd.pk,
                                       to_account_id=acc.home.pk, amount_from=D("100.00"), amount_to=D("1100.00"),
                                       idempotency_key=key())
    assert (x.carrying_base, x.realized_difference) == (D("1040.00"), D("60.00"))
    assert bal(acc.home_usd, base=True) == D("0.00")


def test_revaluation_covers_debts_not_advances_and_is_ceo_only(company, ceo, users, acc):
    day = TODAY
    with as_user(ceo):
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="PURCHASE_ON_CREDIT", entry_date=day,
                   idempotency_key=key(), lines=[
                       Line("6010", "DEBIT", D("50.00"), "USD", amount_base=D("500.00"),
                            expense_category_id=uuid.uuid4()),
                       Line("2010", "CREDIT", D("50.00"), "USD", amount_base=D("500.00"), counterparty_id=SUPPLIER)])
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="REVENUE_ACCEPT", entry_date=day,
                   idempotency_key=key(), lines=[
                       Line("1200", "DEBIT", D("200.00"), "USD", amount_base=D("2000.00"), counterparty_id=CUSTOMER,
                            project_id=PROJECT),
                       Line("4010", "CREDIT", D("200.00"), "USD", amount_base=D("2000.00"), counterparty_id=CUSTOMER,
                            project_id=PROJECT)])
        post_entry(company_id=company.pk, actor_id=ceo.pk, operation_type="CUST_ADVANCE", entry_date=day,
                   idempotency_key=key(), lines=[  # аванс полученный — немонетарная статья, не переоценивается
                       Line("1200", "DEBIT", D("10.00"), "USD", amount_base=D("100.00"), counterparty_id=uuid.uuid4(),
                            project_id=PROJECT),
                       Line("2020", "CREDIT", D("10.00"), "USD", amount_base=D("100.00"), counterparty_id=CUSTOMER,
                            project_id=PROJECT)])
    rate(ceo, "11.00")
    with as_user(users["ACCOUNTANT"]), pytest.raises(Forbidden):
        fx.revalue(company_id=company.pk, actor_id=users["ACCOUNTANT"].pk, as_of=TODAY, idempotency_key=key())
    rev = revalue(ceo)[0]
    by_acc = {(i["account"], i.get("counterparty_id")): D(i["delta"]) for i in rev.items}
    assert by_acc[("2010", str(SUPPLIER))] == D("-50.00")  # долг вырос: убыток
    assert by_acc[("1200", str(CUSTOMER))] == D("200.00")  # дебиторка выросла: доход
    assert not any(i["account"] in ("2020", "1210") for i in rev.items)
    assert (rev.gain_total, rev.loss_total) == (D("210.00"), D("50.00"))
    with as_user(ceo):
        assert ledger_selectors.account_balance(company.pk, "2010", counterparty_id=SUPPLIER).amount_base == D("550.00")
        assert ledger_selectors.account_balance(company.pk, "2020").amount_base == D("100.00")
        assert tb_balanced(company)
    # запись переоценки неизменяема и не видна не-директору
    with pytest.raises(Exception):  # noqa: B017 — триггер БД
        FxRevaluation.unscoped.filter(pk=rev.pk).update(gain_total=D("1.00"))
    with as_user(ceo), pytest.raises(TreasuryError):
        fx.revalue(company_id=company.pk, actor_id=ceo.pk, as_of=TODAY + dt.timedelta(days=1), idempotency_key=key())


def test_exchange_limits_strict_until_set(company, ceo, users, acc):
    fund(ceo, acc.office, "5000.00")
    fund(ceo, acc.home, "5000.00")
    cashier = users["CASHIER"]
    args = {"company_id": company.pk, "from_account_id": acc.office.pk, "to_account_id": acc.office_usd.pk}

    def buy(tjs, usd, user=cashier, **over):
        with as_user(user):
            return services.exchange_currency(**{**args, **over}, actor_id=user.pk, amount_from=D(tjs),
                                              amount_to=D(usd), idempotency_key=key())

    for limits in ((None, None), ("1000.00", None), (None, "1500.00")):  # не задано — обмен только у директора
        set_fx_limits(company, *limits)
        with pytest.raises(FxLimitExceeded):
            buy("110.00", "10.00")
    buy("110.00", "10.00", user=ceo, from_account_id=acc.home.pk, to_account_id=acc.home_usd.pk)  # CEO без лимита
    set_fx_limits(company, "1000.00", "1500.00")
    with pytest.raises(FxLimitExceeded):  # лимит одной операции
        buy("1100.00", "100.00")
    buy("990.00", "90.00")
    with pytest.raises(FxLimitExceeded):  # дневной лимит: 990 + 550 > 1500
        buy("550.00", "50.00")
    buy("440.00", "40.00")
    assert (bal(acc.office_usd), bal(acc.office)) == (D("130.00"), D("3570.00"))
    assert fx.exchange_limits(company.pk) == (D("1000.00"), D("1500.00"))


# ---------------------------------------------------------------- слушатели и состояние передач

def test_transfer_listener_and_role_independent_state(company, ceo, users, acc):
    fund(ceo, acc.office, "1000.00")
    cashier, accountant = users["CASHIER"], users["ACCOUNTANT"]
    events = []

    def listener(event, info):
        events.append((event, info.status, info.amount, info.received_amount))
        assert not hasattr(info, "from_account_id") and not hasattr(info, "sender_id")

    hooks.register_transfer_listener(listener)
    try:
        with as_user(cashier):
            t = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                         to_account_id=acc.bank.pk, amount=D("300.00"), purpose="В банк",
                                         idempotency_key=key())
            services.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                   idempotency_key=key())
        with as_user(accountant):
            services.confirm_transfer(company_id=company.pk, actor_id=accountant.pk, transfer_id=t.pk,
                                      received_amount=D("300.00"), idempotency_key=key())
        with as_user(cashier):
            t2 = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                          to_account_id=acc.bank.pk, amount=D("50.00"), purpose="Отмена",
                                          idempotency_key=key())
            services.cancel_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t2.pk)
    finally:
        hooks.unregister_transfer_listener(listener)
    assert events == [("SENT", "AWAITING_CONFIRMATION", D("300.00"), None),
                      ("RECEIVED", "RECEIVED", D("300.00"), D("300.00")),
                      ("CANCELLED", "CANCELLED", D("50.00"), None)]
    # состояние не зависит от роли: его читает и заявитель, не участвующий в передаче
    with as_user(users["REQUESTER"]):
        state = selectors.transfer_state(company.pk, t.pk)
    assert (state.status, state.amount, state.received_amount) == ("RECEIVED", D("300.00"), D("300.00"))
    assert set(selectors.transfer_states(company.pk, [t.pk, t2.pk])) == {t.pk, t2.pk}
    assert selectors.transfer_state(company.pk, uuid.uuid4()) is None


def test_failing_listener_rolls_back_command(company, ceo, users, acc):
    fund(ceo, acc.office, "1000.00")
    cashier = users["CASHIER"]

    def boom(event, info):
        raise TreasuryError("слушатель отказал")

    with as_user(cashier):
        t = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                     to_account_id=acc.bank.pk, amount=D("300.00"), purpose="В банк",
                                     idempotency_key=key())
        hooks.register_transfer_listener(boom)
        try:
            with pytest.raises(TreasuryError):
                services.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                       idempotency_key=key())
        finally:
            hooks.unregister_transfer_listener(boom)
    t.refresh_from_db()
    assert (t.status, bal(acc.office)) == ("CREATED", D("1000.00"))
    assert not JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_SEND").exists()


# ---------------------------------------------------------------- выплата со счёта

def test_pay_out_from_account_customer_refund(company, ceo, users, acc):
    fund(ceo, acc.onhand, "1000.00")
    debit = Line("2020", "DEBIT", D("400.00"), counterparty_id=CUSTOMER, project_id=PROJECT)
    args = {"company_id": company.pk, "actor_id": ceo.pk, "money_account_id": acc.onhand.pk, "amount": D("400.00"),
            "debit_line": debit, "operation_type": "CUST_REFUND_ADV", "entry_date": TODAY}
    k = key()
    with as_user(ceo):
        entry = services.pay_out_from_account(**args, idempotency_key=k, description="Возврат аванса")
        assert services.pay_out_from_account(**args, idempotency_key=k, description="Возврат аванса").pk == entry.pk
        for bad in ({"operation_type": "PAY_CASHIER"}, {"amount": D("399.00")}, {"amount": D("5000.00")},
                    {"debit_line": Line("2020", "CREDIT", D("400.00"), counterparty_id=CUSTOMER, project_id=PROJECT)},
                    {"debit_line": Line("1020", "DEBIT", D("400.00"), money_account_id=acc.office.pk)}):
            with pytest.raises(LedgerError):
                services.pay_out_from_account(**{**args, **bad}, idempotency_key=key())
    assert (bal(acc.onhand), entry.is_confidential) == (D("600.00"), True)
    with as_user(users["CASHIER"]), pytest.raises(LedgerError):  # чужой и скрытый счёт для кассира не существует
        services.pay_out_from_account(**{**args, "actor_id": users["CASHIER"].pk}, idempotency_key=key())
    assert bal(acc.onhand) == D("600.00")


def test_pay_out_in_foreign_currency_books_realized_difference(company, ceo, users, acc):
    fund(ceo, acc.home_usd, "100.00", fx_rate=D("10.00"))
    debit = Line("2020", "DEBIT", D("40.00"), "USD", amount_base=D("420.00"), counterparty_id=CUSTOMER,
                 project_id=PROJECT)
    with as_user(ceo):
        entry = services.pay_out_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk, amount=D("40.00"),
            debit_line=debit, operation_type="CUST_REFUND_ADV", entry_date=TODAY, idempotency_key=key())
        lines = {(ln.account_code, ln.side): ln.amount_base for ln in EntryLine.unscoped.filter(entry=entry)}
        assert lines == {("2020", "DEBIT"): D("420.00"), ("1010", "CREDIT"): D("400.00"),
                         ("4030", "CREDIT"): D("20.00")}
        with pytest.raises(InvalidLine):
            services.pay_out_from_account(
                company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk, amount=D("10.00"),
                debit_line=Line("2020", "DEBIT", D("10.00"), counterparty_id=CUSTOMER, project_id=PROJECT),
                operation_type="CUST_REFUND_ADV", entry_date=TODAY, idempotency_key=key())
    assert (bal(acc.home_usd), bal(acc.home_usd, base=True)) == (D("60.00"), D("600.00"))


# ---------------------------------------------------------------- API

def post(client, url, body=None, k=True):
    headers = {"Idempotency-Key": str(uuid.uuid4()) if k is True else k} if k else {}
    return client.post(f"/api/v1/{url}", body or {}, format="json", headers=headers)


def test_summary_reports_transit_separately(company, ceo, users, acc, api_client_for):
    fund(ceo, acc.home, "10000.00")
    with as_user(ceo):
        t = services.create_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home.pk,
                                     to_account_id=acc.office.pk, amount=D("1500.50"), purpose="В кассу",
                                     idempotency_key=key())
        services.send_transfer(company_id=company.pk, actor_id=ceo.pk, transfer_id=t.pk, idempotency_key=key())
    row = next(r for r in api_client_for("CEO").get("/api/v1/treasury/summary").json()["results"]
               if r["currency"] == "TJS")
    assert (row["balance_on_accounts"], row["in_transit"], row["balance_with_transit"], row["balance_total"]) == (
        "8499.50", "1500.50", "10000.00", "8499.50")
    assert api_client_for("CASHIER").get("/api/v1/treasury/summary").status_code == 404


def test_fx_rates_and_revaluations_api(company, ceo, users, acc, api_client_for):
    c = api_client_for("CEO")
    fund(ceo, acc.home_usd, "100.00", fx_rate=D("10.00"))
    body = {"currency": "USD", "rate": "10.50000000", "date": str(TODAY)}
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        other = api_client_for(role)
        assert post(other, "fx-rates", body).status_code == 404
        assert post(other, "fx-rates/sync", {"date": str(TODAY)}).status_code == 404
        assert other.get("/api/v1/fx-revaluations").status_code == 404
        assert other.get(f"/api/v1/fx-revaluations/preview?date={TODAY}").status_code == 404
        assert post(other, "fx-revaluations", {"date": str(TODAY)}).status_code == 404
    assert post(c, "fx-rates", body, k=False).status_code == 400
    k = str(uuid.uuid4())
    first = post(c, "fx-rates", body, k=k)
    assert first.status_code == 201 and first.json()["source"] == "MANUAL" and "Idempotent-Replay" not in first
    replay = post(c, "fx-rates", body, k=k)
    assert (replay.status_code, replay["Idempotent-Replay"], replay.json()["id"]) == (201, "true", first.json()["id"])
    assert post(c, "fx-rates", {**body, "rate": "10.60000000"}, k=k).status_code == 409
    assert FxRate.unscoped.filter(company=company).count() == 1
    # курсы — справочные данные: читают все роли, остатков в них нет
    seen = api_client_for("CASHIER").get("/api/v1/fx-rates?currency=USD").json()["results"]
    assert [(r["rate"], r["source"]) for r in seen] == [("10.50000000", "MANUAL")]
    sync = post(c, "fx-rates/sync", {"date": str(TODAY)})
    assert sync.status_code == 503 and sync.json()["error"]["code"] == "fx_source_not_configured"
    prev = c.get(f"/api/v1/fx-revaluations/preview?date={TODAY}").json()["results"]
    assert [(p["account"], p["delta"]) for p in prev] == [("1010", "50.00")]
    stale_rate = post(api_client_for("CEO", fresh_mfa=False), "fx-rates", {**body, "date": str(TODAY)})
    assert stale_rate.status_code == 403 and stale_rate.json()["error"]["code"] == "mfa_step_up_required"
    stale = post(api_client_for("CEO", fresh_mfa=False), "fx-revaluations", {"date": str(TODAY)})
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "mfa_step_up_required"
    k = str(uuid.uuid4())
    done = post(c, "fx-revaluations", {"date": str(TODAY)}, k=k)
    assert done.status_code == 201 and done.json()["results"][0]["gain_total"] == "50.00"
    again = post(c, "fx-revaluations", {"date": str(TODAY)}, k=k)
    assert again["Idempotent-Replay"] == "true" and again.json() == done.json()
    assert JournalEntry.unscoped.filter(company=company, operation_type="FX_REVAL_GAIN").count() == 1
    listed = c.get("/api/v1/fx-revaluations").json()["results"]
    assert len(listed) == 1 and "float" not in json.dumps(listed) and listed[0]["rate"] == "10.50000000"


def test_idempotent_replay_header_on_money_commands(company, ceo, users, acc, api_client_for):
    fund(ceo, acc.home, "2000.00")
    c = api_client_for("CEO")
    data = {"from_money_account_id": str(acc.home.pk), "to_money_account_id": str(acc.office.pk),
            "amount": "500.00", "purpose": "В офисную кассу"}
    k = str(uuid.uuid4())
    created = post(c, "transfers", data, k=k)
    replay = post(c, "transfers", data, k=k)
    assert "Idempotent-Replay" not in created and replay["Idempotent-Replay"] == "true"
    assert replay.json() == created.json()
    k = str(uuid.uuid4())
    sent = post(c, f"transfers/{created.json()['id']}/send", k=k)
    again = post(c, f"transfers/{created.json()['id']}/send", k=k)
    assert sent.status_code == 200 and again["Idempotent-Replay"] == "true" and again.json() == sent.json()
    assert JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_SEND").count() == 1
    assert bal(acc.home) == D("1500.00")
    # отказ не запоминается: после ошибки тот же ключ выполняет команду заново
    k = str(uuid.uuid4())
    too_much = {**data, "amount": "99999.00"}
    t = post(c, "transfers", too_much, k=str(uuid.uuid4())).json()
    failed = post(c, f"transfers/{t['id']}/send", k=k)
    assert failed.status_code >= 400 and bal(acc.home) == D("1500.00")
    fund(ceo, acc.onhand, "100000.00")
    with as_user(ceo):
        services.instant_transfer(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.onhand.pk,
                                  to_account_id=acc.home.pk, amount=D("100000.00"), purpose="Пополнение",
                                  idempotency_key=key())
    retried = post(c, f"transfers/{t['id']}/send", k=k)
    assert retried.status_code == 200 and "Idempotent-Replay" not in retried
    assert bal(acc.home) == D("1501.00")


def test_backdated_revaluation_strict_for_manual_and_self_correcting_on_close(company, ceo, users, acc):
    """Переоценка задним числом при выбывшей валюте: вручную запрещена; при закрытии месяца поправка, попавшая
    на счёт без валюты, снимается следующей переоценкой, а суммарный курсовой результат остаётся верным."""
    from apps.treasury.exceptions import FxRevaluationBackdated
    from apps.treasury.models import RevaluationTrigger

    prev_end = TODAY.replace(day=1) - dt.timedelta(days=1)
    with as_user(ceo):
        services.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk,
                                     amount=D("100.00"), entry_date=prev_end, idempotency_key=key(),
                                     fx_rate=D("10.00"))  # 100 USD = 1000 TJS
    fund(ceo, acc.home, "0.01")
    rate(ceo, "10.90", on=prev_end)
    rate(ceo, "11.00")
    with as_user(ceo):  # валюта полностью продана уже в текущем месяце: реализовано 1100 − 1000 = 100
        x = services.exchange_currency(company_id=company.pk, actor_id=ceo.pk, from_account_id=acc.home_usd.pk,
                                       to_account_id=acc.home.pk, amount_from=D("100.00"), amount_to=D("1100.00"),
                                       idempotency_key=key())
    assert x.realized_difference == D("100.00")
    with pytest.raises(FxRevaluationBackdated):
        revalue(ceo, as_of=prev_end)
    assert not JournalEntry.unscoped.filter(company=company, operation_type__startswith="FX_REVAL").exists()

    closing = revalue(ceo, as_of=prev_end, trigger=RevaluationTrigger.PERIOD_CLOSE)[0]  # закрытие прошлого месяца
    assert closing.gain_total == D("90.00")
    assert (bal(acc.home_usd), bal(acc.home_usd, base=True)) == (D("0.00"), D("90.00"))  # стоимость без валюты
    nxt = revalue(ceo)[0]  # следующая переоценка снимает остаток стоимости
    assert nxt.loss_total == D("90.00")
    assert (bal(acc.home_usd), bal(acc.home_usd, base=True)) == (D("0.00"), D("0.00"))
    with as_user(ceo):
        total = (ledger_selectors.account_balance(company.pk, "4030").amount_base
                 + ledger_selectors.account_balance(company.pk, "4031").amount_base
                 - ledger_selectors.account_balance(company.pk, "6050").amount_base
                 - ledger_selectors.account_balance(company.pk, "6051").amount_base)
        assert total == D("100.00")  # продано за 1100 то, что стоило 1000
        assert tb_balanced(company)


def test_background_nbt_load_runs_as_system_and_is_idempotent(company, ceo, users):
    """Фоновая задача пишет курс в контексте SYSTEM (без пользователя-CEO); повтор не дублирует запись;
    расходящийся курс НБТ на ту же дату не перезаписывает прежний, а возвращается для разбора."""
    from apps.treasury import tasks

    values = {"v": D("10.91230000")}

    class Fake(fx.NbtRateLoader):
        def fetch(self, currency, on_date):
            return values["v"]

    assert tasks.load_nbt_rates(company_ids=[str(company.pk)], on_date=TODAY)[str(company.pk)]["status"] == \
        "not_configured"
    fx.set_nbt_loader(Fake())
    try:
        first = tasks.load_nbt_rates(company_ids=[str(company.pk)], on_date=TODAY.isoformat())[str(company.pk)]
        again = tasks.load_nbt_rates(company_ids=[str(company.pk)], on_date=TODAY)[str(company.pk)]
        values["v"] = D("10.95000000")
        changed = tasks.load_nbt_rates(company_ids=[str(company.pk)], on_date=TODAY)[str(company.pk)]
    finally:
        fx.set_nbt_loader(fx.NbtRateLoader())
    assert "USD" in first["created"] and "USD" in again["existing"] and "USD" in changed["mismatch"]
    with as_user(ceo):
        rows = list(FxRate.unscoped.filter(company_id=company.pk, currency_id="USD", rate_date=TODAY, source="NBT"))
    assert [(r.rate, r.created_by_id) for r in rows] == [(D("10.91230000"), None)]


def test_background_nbt_load_cannot_be_used_by_staff_context(company, users):
    """Вне контекста SYSTEM/CEO вставка курса отклоняется самой БД (второй слой AGENT-01) — проверка, что задача
    не обходит её, а действительно ставит роль SYSTEM: под кассиром прямая запись курса невозможна."""
    from django.db import DatabaseError, transaction

    from conftest import STRICT_APP_ROLE
    if not STRICT_APP_ROLE:
        pytest.skip("проверка политики БД — только в строгом режиме TEST_AS_APP_ROLE=2")
    with as_user(users["CASHIER"]), pytest.raises(DatabaseError), transaction.atomic():
        fx._insert_rate(company_id=company.pk, actor_id=None, currency="USD", rate=D("10.00000000"),
                        rate_date=TODAY, source="NBT")

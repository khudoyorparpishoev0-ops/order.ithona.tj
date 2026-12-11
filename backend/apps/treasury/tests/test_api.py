"""API казначейства: T-32 (кассир и домашняя касса), идемпотентность, фильтрация полей по роли, изоляция компаний.

Запросы идут через RequestContextMiddleware — то есть под ролью fin_app с RLS, как в рабочей системе.
"""
import json
import uuid

import pytest

from apps.ledger.models import JournalEntry
from apps.ledger.services import business_today
from apps.treasury import services
from conftest import client_for

from .conftest import D, as_user, bal, fund

pytestmark = pytest.mark.django_db
TODAY = business_today()
SECRET_WORDS = ("HOME_CASH", "CEO_ON_HAND", "Домашняя касса", "Деньги у директора", "1005", "1010")


def post(client, url, body=None, key=True):
    headers = {"Idempotency-Key": str(uuid.uuid4()) if key is True else key} if key else {}
    return client.post(f"/api/v1/{url}", body or {}, format="json", headers=headers)


def get(client, url):
    return client.get(f"/api/v1/{url}")


def body(resp) -> str:
    return json.dumps(resp.json(), ensure_ascii=False)


@pytest.fixture
def clients(api_client_for):
    return {r: api_client_for(r) for r in ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")}


def test_requires_full_session(anon_client, api_client_for, acc):
    assert get(anon_client, "money-accounts").status_code in (401, 403)
    assert get(api_client_for("CASHIER", mfa_ok=False), "money-accounts").status_code == 403  # без второго фактора


def test_t32_cashier_cannot_reach_home_cash_or_ceo_on_hand(company, ceo, users, acc, clients):
    fund(ceo, acc.home, "5000.00")
    fund(ceo, acc.onhand, "700.00")
    fund(ceo, acc.office, "1000.00")
    cashier = clients["CASHIER"]
    listing = get(cashier, "money-accounts")
    assert listing.status_code == 200
    assert {a["kind"] for a in listing.json()["results"]} == {"OFFICE_CASH"}
    assert not any(w in body(listing) for w in SECRET_WORDS)
    assert "is_confidential" not in body(listing)
    missing = get(cashier, f"money-accounts/{uuid.uuid4()}")
    for hidden in (acc.home, acc.onhand, acc.home_usd):
        for url in (f"money-accounts/{hidden.pk}", f"money-accounts/{hidden.pk}/operations",
                    f"cash-reconciliations/preview?money_account_id={hidden.pk}&date={TODAY}"):
            r = get(cashier, url)
            assert r.status_code == 404, url
            if "preview" not in url and "operations" not in url:
                assert r.json() == missing.json()  # неотличимо от несуществующего
        r = post(cashier, "transfers", {"from_money_account_id": str(hidden.pk),
                                        "to_money_account_id": str(acc.office.pk), "amount": "1.00", "purpose": "x"})
        assert r.status_code == 404
        r = post(cashier, "transfers", {"from_money_account_id": str(acc.office.pk),
                                        "to_money_account_id": str(hidden.pk), "amount": "1.00", "purpose": "x"})
        assert r.status_code == 404
        r = post(cashier, "cash-reconciliations", {"money_account_id": str(hidden.pk), "date": str(TODAY),
                                                   "actual_balance": "0.00"})
        assert r.status_code == 404
    r = post(cashier, "transfers/instant", {"from_money_account_id": str(acc.onhand.pk),
                                            "to_money_account_id": str(acc.home.pk), "amount": "1.00"})
    assert r.status_code == 404
    for url in ("treasury/summary", "reservations"):  # общий баланс и резервы — только директор
        assert get(cashier, url).status_code == 403
    assert post(cashier, f"money-accounts/{acc.home.pk}/opening-balance",
                {"amount": "1.00", "date": str(TODAY)}).status_code == 403
    assert post(cashier, "money-accounts", {"kind": "HOME_CASH", "name": "x", "currency": "TJS"}).status_code == 403
    assert (bal(acc.home), bal(acc.onhand)) == (D("5000.00"), D("700.00"))
    # остальные роли — то же
    for role in ("ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        assert get(clients[role], f"money-accounts/{acc.home.pk}").status_code == 404
        assert get(clients[role], "treasury/summary").status_code == 403
        assert not any(w in body(get(clients[role], "money-accounts")) for w in SECRET_WORDS)
        assert get(clients[role], "transfers").json()["results"] == []


def test_ceo_sees_everything_and_summary(company, ceo, users, acc, clients):
    fund(ceo, acc.home, "5000.00")
    fund(ceo, acc.office, "1000.00")
    c = clients["CEO"]
    kinds = [a["kind"] for a in get(c, "money-accounts").json()["results"]]
    assert {"HOME_CASH", "CEO_ON_HAND", "OFFICE_CASH", "BANK", "ACCOUNTABLE"} <= set(kinds)
    assert get(c, f"money-accounts/{acc.home.pk}").json()["balance"] == "5000.00"
    summary = {s["currency"]: s for s in get(c, "treasury/summary").json()["results"]}
    assert summary["TJS"]["balance_total"] == "6000.00" and summary["TJS"]["free"] == "6000.00"
    ops = get(c, f"money-accounts/{acc.home.pk}/operations").json()["results"]
    assert [o["operation_type"] for o in ops] == ["OPENING_PROVISIONAL"]


def test_accountant_sees_assigned_bank_without_balance(company, ceo, users, acc, clients):
    fund(ceo, acc.bank, "9000.00")
    rows = {a["kind"]: a for a in get(clients["ACCOUNTANT"], "money-accounts").json()["results"]}
    assert set(rows) == {"BANK", "ACCOUNTABLE"}
    assert "balance" not in rows["BANK"] and rows["ACCOUNTABLE"]["balance"] == "0.00"
    assert "9000" not in body(get(clients["ACCOUNTANT"], f"money-accounts/{acc.bank.pk}"))
    assert get(clients["ACCOUNTANT"], f"money-accounts/{acc.bank.pk}/operations").status_code == 404
    assert get(clients["ACCOUNTANT"], f"money-accounts/{acc.office.pk}").status_code == 404  # чужая касса


def test_transfer_flow_via_api_and_idempotency(company, ceo, users, acc, clients):
    fund(ceo, acc.home, "2000.00")
    c, cashier = clients["CEO"], clients["CASHIER"]
    data = {"from_money_account_id": str(acc.home.pk), "to_money_account_id": str(acc.office.pk),
            "amount": "500.00", "purpose": "В офисную кассу"}
    assert post(c, "transfers", data, key=False).status_code == 400
    assert post(c, "transfers", data, key=False).json()["error"]["code"] == "idempotency_key_required"
    k = str(uuid.uuid4())
    created = post(c, "transfers", data, key=k)
    assert created.status_code == 201 and created.json()["status"] == "CREATED"
    assert post(c, "transfers", data, key=k).json()["id"] == created.json()["id"]  # повтор — та же передача
    assert post(c, "transfers", {**data, "amount": "501.00"}, key=k).status_code == 409
    tid = created.json()["id"]
    assert post(c, f"transfers/{tid}/send", key=False).status_code == 400
    assert post(cashier, f"transfers/{tid}/send").status_code == 403  # кассир — получатель, не отправитель
    k = str(uuid.uuid4())
    sent = post(c, f"transfers/{tid}/send", key=k)
    assert sent.status_code == 200 and sent.json()["status"] == "AWAITING_CONFIRMATION"
    assert post(c, f"transfers/{tid}/send", key=k).status_code == 200  # повтор запроса
    assert post(c, f"transfers/{tid}/send").status_code == 409  # другая попытка отправки
    assert JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_SEND").count() == 1
    assert bal(acc.home) == D("1500.00")
    # кассир видит передачу, но не источник
    seen = get(cashier, f"transfers/{tid}")
    assert seen.status_code == 200 and seen.json()["from"] == {"display": "Генеральный директор"}
    assert not any(w in body(seen) for w in SECRET_WORDS) and str(acc.home.pk) not in body(seen)
    assert not any(w in body(get(cashier, "transfers")) for w in SECRET_WORDS)
    assert get(clients["ACCOUNTANT"], f"transfers/{tid}").status_code == 404
    assert post(clients["ACCOUNTANT"], f"transfers/{tid}/confirm-receipt").status_code == 404
    assert post(c, f"transfers/{tid}/confirm-receipt").status_code == 403
    assert post(cashier, f"transfers/{tid}/confirm-receipt", {"received_amount": "450.00"}).status_code == 422
    k = str(uuid.uuid4())
    done = post(cashier, f"transfers/{tid}/confirm-receipt", {"received_amount": "500.00"}, key=k)
    assert done.status_code == 200 and done.json()["status"] == "RECEIVED"
    assert post(cashier, f"transfers/{tid}/confirm-receipt", {"received_amount": "500.00"}, key=k).status_code == 200
    assert JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_RECEIVE").count() == 1
    assert bal(acc.office) == D("500.00")
    assert not any(w in body(get(cashier, f"money-accounts/{acc.office.pk}/operations")) for w in SECRET_WORDS)
    assert post(c, f"transfers/{tid}/cancel", key=False).status_code == 409


def test_discrepancy_and_resolution_via_api(company, ceo, users, acc, clients):
    fund(ceo, acc.home, "2000.00")
    c, cashier = clients["CEO"], clients["CASHIER"]
    tid = post(c, "transfers", {"from_money_account_id": str(acc.home.pk), "to_money_account_id": str(acc.office.pk),
                                "amount": "500.00", "purpose": "В офис"}).json()["id"]
    post(c, f"transfers/{tid}/send")
    assert post(cashier, f"transfers/{tid}/report-discrepancy", {"received_amount": "500.00"}).status_code == 422
    r = post(cashier, f"transfers/{tid}/report-discrepancy", {"received_amount": "470.00"})
    assert r.status_code == 200 and r.json()["status"] == "DISCREPANCY"
    assert (bal(acc.office), bal(acc.home)) == (D("470.00"), D("1500.00"))
    payload = {"resolution": "RETURN", "adjustment_id": str(uuid.uuid4()), "reason": "Пересчитано"}
    assert post(cashier, f"transfers/{tid}/resolve-discrepancy", payload).status_code == 403
    r = post(c, f"transfers/{tid}/resolve-discrepancy", payload)
    assert r.status_code == 200 and r.json()["discrepancy_resolution"] == "RETURN"
    assert bal(acc.home) == D("1530.00")


def test_instant_opening_reconciliation_fx_via_api(company, ceo, users, acc, clients):
    c, cashier = clients["CEO"], clients["CASHIER"]
    k = str(uuid.uuid4())
    opening = {"amount": "1000.00", "date": str(TODAY)}
    assert post(c, f"money-accounts/{acc.onhand.pk}/opening-balance", opening, key=k).status_code == 201
    assert post(c, f"money-accounts/{acc.onhand.pk}/opening-balance", opening, key=k).status_code == 201
    r = post(c, f"money-accounts/{acc.onhand.pk}/opening-balance", opening)
    assert r.status_code == 422 and r.json()["error"]["code"] == "opening_source_conflict"
    assert bal(acc.onhand) == D("1000.00")
    k = str(uuid.uuid4())
    inst = {"from_money_account_id": str(acc.onhand.pk), "to_money_account_id": str(acc.home.pk), "amount": "400.00"}
    assert post(c, "transfers/instant", inst, key=k).json()["status"] == "RECEIVED"
    assert post(c, "transfers/instant", inst, key=k).status_code == 201
    assert (bal(acc.onhand), bal(acc.home)) == (D("600.00"), D("400.00"))
    bad = post(c, "transfers/instant", {**inst, "to_money_account_id": str(acc.office.pk)})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "instant_transfer_not_allowed"
    # кассир: обмен и сверка своей кассы
    fund(ceo, acc.office, "5000.00")
    fxd = {"from_money_account_id": str(acc.office.pk), "to_money_account_id": str(acc.office_usd.pk),
           "from_amount": "1100.00", "to_amount": "100.00"}
    assert post(cashier, "fx-exchanges/quote", fxd, key=False).json()["actual_rate"] == "11.00000000"
    k = str(uuid.uuid4())
    assert post(cashier, "fx-exchanges", fxd, key=False).status_code == 400
    assert post(cashier, "fx-exchanges", fxd, key=k).status_code == 201
    assert post(cashier, "fx-exchanges", fxd, key=k).status_code == 201
    assert (bal(acc.office), bal(acc.office_usd)) == (D("3900.00"), D("100.00"))
    assert len(get(cashier, "fx-exchanges").json()["results"]) == 1
    assert get(clients["ACCOUNTANT"], "fx-exchanges").json()["results"] == []
    prev = get(cashier, f"cash-reconciliations/preview?money_account_id={acc.office.pk}&date={TODAY}").json()
    assert (prev["calculated"], prev["fx_out"]) == ("3900.00", "1100.00")
    rec = post(cashier, "cash-reconciliations", {"money_account_id": str(acc.office.pk), "date": str(TODAY),
                                                 "actual_balance": "3890.00", "explanation": "нет 10"})
    assert rec.status_code == 201 and rec.json()["status"] == "DISCREPANCY" and rec.json()["difference"] == "-10.00"
    assert bal(acc.office) == D("3900.00")
    assert len(get(cashier, "cash-reconciliations").json()["results"]) == 1
    assert get(clients["ACCOUNTANT"], "cash-reconciliations").json()["results"] == []


def test_other_company_gets_404(company, ceo, users, acc, other_company, other_ceo, clients):
    fund(ceo, acc.office, "1000.00")
    with as_user(users["CASHIER"]):
        t = services.create_transfer(company_id=company.pk, actor_id=users["CASHIER"].pk, amount=D("5"),
                                     from_account_id=acc.office.pk, to_account_id=acc.bank.pk, purpose="x",
                                     idempotency_key="k1")
    stranger = client_for(other_ceo)
    assert get(stranger, "money-accounts").json()["results"] == []
    assert get(stranger, "transfers").json()["results"] == []
    assert get(stranger, "treasury/summary").json()["results"] == []
    for url in (f"money-accounts/{acc.office.pk}", f"money-accounts/{acc.office.pk}/operations",
                f"transfers/{t.pk}"):
        assert get(stranger, url).status_code == 404
    assert post(stranger, f"transfers/{t.pk}/send").status_code == 404
    assert post(stranger, f"transfers/{t.pk}/cancel", key=False).status_code == 404
    assert post(stranger, f"money-accounts/{acc.office.pk}/opening-balance",
                {"amount": "1.00", "date": str(TODAY)}).status_code == 404
    assert post(stranger, "transfers", {"from_money_account_id": str(acc.office.pk), "amount": "1.00",
                                        "to_money_account_id": str(acc.bank.pk), "purpose": "x"}).status_code == 404
    assert bal(acc.office) == D("1000.00")

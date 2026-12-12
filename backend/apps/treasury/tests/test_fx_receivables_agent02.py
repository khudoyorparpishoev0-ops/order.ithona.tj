"""AGENT-02: курсовые разницы при расчётах с заказчиком в USD сквозь receivables (находка R2).

Курс поступления выше, ниже и равен курсу признания; частичная оплата; аванс в USD + приёмка + автозачёт.
Инварианты: проводка сбалансирована в TJS; закрытая в валюте позиция 1200/2020 имеет нулевой остаток и в TJS;
разница — только на 4030/6050. Загрузка курсов НБТ здесь не участвует (курсы MANUAL); реальная загрузка НБТ
проверена только на заглушке.
"""
from decimal import Decimal as D

import pytest

from apps.ledger.models import EntryLine
from apps.projects.models import Contract
from apps.receivables import services
from apps.receivables.tests.test_receivables import as_ceo, deal, key  # noqa: F401 — фикстура
from apps.treasury import services as treasury

pytestmark = pytest.mark.django_db
# ruff: noqa: F811 — фикстура deal импортирована из тестов receivables


def _usd(deal):
    with as_ceo(deal):
        return treasury.create_money_account(company_id=deal.company.pk, actor_id=deal.ceo.pk, kind="BANK",
                                             name="Банк USD QA", currency="USD", responsible_user_id=None)


def _contract(deal, number="Д-USD-A02"):
    return Contract.unscoped.create(company=deal.company, project=deal.project, number=number,
                                    amount=D("10000.00"), currency_id="USD")


def _lines(entry_id):
    out = {}
    for ln in EntryLine.unscoped.filter(entry_id=entry_id):
        k = (ln.account.code, ln.side)
        a, b = out.get(k, (D("0"), D("0")))
        out[k] = (a + ln.amount, b + ln.amount_base)
    return out


def _balanced(entry_id):
    rows = EntryLine.unscoped.filter(entry_id=entry_id)
    deb = sum((r.amount_base for r in rows if r.side == "DEBIT"), D("0"))
    cred = sum((r.amount_base for r in rows if r.side == "CREDIT"), D("0"))
    return deb == cred


def _position(deal, code, contract):
    rows = EntryLine.unscoped.filter(company_id=deal.company.pk, account__code=code, currency="USD",
                                     counterparty_id=deal.customer.pk)
    a = sum(((r.amount if r.side == "DEBIT" else -r.amount) for r in rows), D("0"))
    b = sum(((r.amount_base if r.side == "DEBIT" else -r.amount_base) for r in rows), D("0"))
    return a, b


def _accept(deal, contract, amount, rate):
    with as_ceo(deal):
        return services.accept_work({"contract_id": contract.pk, "amount": D(amount), "fx_rate": rate}, key())[0]


def _pay(deal, contract, usd, amount, rate, allocations):
    with as_ceo(deal):
        return services.register_receipt({"contract_id": contract.pk, "kind": "PARTIAL", "amount": D(amount),
                                          "money_account_id": usd.pk, "fx_rate": rate,
                                          "allocations": allocations}, key())[0]


@pytest.mark.parametrize(("rate", "fx"), [("11.00000000", ("4030", "CREDIT", "100.00")),
                                          ("9.50000000", ("6050", "DEBIT", "50.00")),
                                          ("10.00000000", None)])
def test_full_usd_settlement_at_higher_lower_equal_rate(deal, rate, fx):
    usd, c = _usd(deal), _contract(deal)
    _accept(deal, c, "100.00", "10.00000000")
    r = _pay(deal, c, usd, "100.00", rate, [{"target": "RECEIVABLE", "contract_id": c.pk, "amount": D("100.00")}])
    lines = _lines(r.payment_entry_id)
    assert _balanced(r.payment_entry_id)
    assert lines[("1200", "CREDIT")] == (D("100.00"), D("1000.00"))
    fx_lines = {k: v for k, v in lines.items() if k[0] in ("4030", "6050")}
    if fx is None:
        assert fx_lines == {}
    else:
        assert list(fx_lines) == [(fx[0], fx[1])] and fx_lines[(fx[0], fx[1])][1] == D(fx[2])
    assert _position(deal, "1200", c) == (D("0.00"), D("0.00"))


def test_partial_usd_settlements_close_position_to_zero_in_base(deal):
    usd, c = _usd(deal), _contract(deal)
    _accept(deal, c, "100.00", "10.33333333")  # балансовая стоимость с округлением: 1033.33
    for amount, rate in (("33.33", "10.70000000"), ("33.33", "9.90000000"), ("33.34", "10.10000000")):
        r = _pay(deal, c, usd, amount, rate, [{"target": "RECEIVABLE", "contract_id": c.pk, "amount": D(amount)}])
        assert _balanced(r.payment_entry_id)
    assert _position(deal, "1200", c) == (D("0.00"), D("0.00")), "хвост округления остался на 1200"


def test_usd_advance_then_acceptance_offset_leaves_no_base_residue(deal):
    usd, c = _usd(deal), _contract(deal)
    with as_ceo(deal):
        services.register_receipt({"contract_id": c.pk, "kind": "ADVANCE", "amount": D("100.00"),
                                   "money_account_id": usd.pk, "fx_rate": "11.00000000", "allocations": [
                                       {"target": "ADVANCE", "contract_id": c.pk, "amount": D("100.00")}]}, key())
    acc = _accept(deal, c, "100.00", "10.00000000")
    assert acc.offset_amount == D("100.00")
    for entry_id in (acc.entry_id, acc.offset_entry_id):
        assert _balanced(entry_id)
    assert _position(deal, "2020", c) == (D("0.00"), D("0.00")), "аванс закрыт в валюте, но не в TJS"
    assert _position(deal, "1200", c) == (D("0.00"), D("0.00")), "дебиторка закрыта в валюте, но не в TJS"


def test_usd_receipt_replay_is_idempotent(deal):
    usd, c = _usd(deal), _contract(deal)
    _accept(deal, c, "100.00", "10.00000000")
    body = {"contract_id": c.pk, "kind": "PARTIAL", "amount": D("40.00"), "money_account_id": usd.pk,
            "fx_rate": "11.00000000", "allocations": [{"target": "RECEIVABLE", "contract_id": c.pk,
                                                       "amount": D("40.00")}]}
    k = key()
    with as_ceo(deal):
        a, created_a = services.register_receipt(dict(body), k)
        b, created_b = services.register_receipt(dict(body), k)
    assert (created_a, created_b, a.pk) == (True, False, b.pk)
    assert _position(deal, "1200", c) == (D("60.00"), D("600.00"))

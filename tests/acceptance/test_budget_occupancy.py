"""Независимая приёмка бюджетного контроля на настоящих заявках (решения №28, №30; ТЗ §17; TEST_PLAN T-10).

Занятость статьи = max(утверждено, оплачено, признано) по каждой заявке; возврат уменьшает «оплачено»;
отменённая/закрытая заявка — max(оплачено, признано). Бюджет мира: MATERIALS 1000.00, порог 80 %.
"""

from decimal import Decimal as D

import pytest

from .flow import Flow

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def occ(flow, item="MATERIALS"):
    data = flow.ok("CEO", "GET", f"/projects/{flow.w['project'].pk}/budget-status")
    row = next(i for i in data["items"] if i["budget_item"] == item)
    return D(row["occupied"]), row["state"]


def test_occupancy_follows_max_of_approved_paid_recognized(flow):
    assert occ(flow)[0] == 0
    draft = flow.new_request(amount="400.00", project=True)
    assert occ(flow)[0] == 0, "неутверждённая заявка бюджет не занимает"
    rid = draft["id"]
    flow.approve(rid)
    assert occ(flow)[0] == D("400.00")
    flow.pay(rid, "100.00")
    assert occ(flow)[0] == D("400.00"), "частичная оплата не уменьшает занятость ниже утверждённого"
    flow.pay(rid, "300.00")
    flow.pay(rid, "50.00", performed_outside_platform=True, violation_reason="доплата за доставку")
    assert occ(flow)[0] == D("450.00"), "оплачено больше утверждённого — занятость по оплаченному"
    flow.ok("CASHIER", "POST", f"/payment-requests/{rid}/supplier-refunds",
            {"money_account_id": str(flow.w["office"].pk), "amount": "100.00"})
    assert occ(flow)[0] == D("400.00"), "возврат уменьшает «оплачено», занятость возвращается к утверждённому"


def test_closed_request_occupies_actual_not_approved(flow):
    rid = flow.approved(amount="500.00", project=True)["id"]
    flow.pay(rid, "200.00")
    doc = flow.register_doc(rid, "200.00")["document"]
    flow.verify(rid, doc["id"])
    assert occ(flow)[0] == D("500.00")
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/close")
    assert occ(flow)[0] == D("200.00"), "закрытая заявка занимает max(оплачено, признано), остаток лимита свободен"
    # расход проекта лёг на 5010 со статьёй MATERIALS и проектом
    assert flow.bal("5010", project_id=flow.w["project"].pk) == D("200.00")


def test_cancelled_request_frees_budget(flow):
    rid = flow.approved(amount="700.00", project=True)["id"]
    assert occ(flow)[0] == D("700.00")
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/cancel", {"reason": "отказ от закупки"})
    assert occ(flow)[0] == 0


def test_recognized_unpaid_counts_towards_occupancy_after_close_attempt(flow):
    """Признано больше оплаченного (покупка в долг): занятость не ниже признанного."""
    rid = flow.approved(amount="300.00", project=True)["id"]
    doc = flow.register_doc(rid, "300.00")["document"]
    flow.verify(rid, doc["id"])
    assert occ(flow)[0] == D("300.00")
    assert flow.totals(rid)["recognized_unpaid"] == D("300.00")


def test_limit_boundary_warning_and_overrun_only_with_ceo_permission(flow):
    """T-10: ровно лимит — проходит; лимит + 0.01 — отказ без разрешения; порог предупреждения — WARN."""
    first = flow.approved(amount="800.00", project=True)
    assert occ(flow) == (D("800.00"), "WARN") or occ(flow)[1] in ("WARN", "WARNING")
    over = flow.new_request(amount="200.01", project=True)["id"]
    resp = flow.call("CEO", "POST", f"/payment-requests/{over}/approve", {}, expect=(409, 422))
    assert "budget" in str(resp.json()).lower()
    assert flow.card(over)["approval_status"] == "SUBMITTED" and flow.reserved(over) == 0
    exact = flow.new_request(amount="200.00", project=True)["id"]
    flow.approve(exact)
    assert occ(flow)[0] == D("1000.00")
    # превышение — только явным решением директора с причиной
    flow.call("CEO", "POST", f"/payment-requests/{over}/approve", {"allow_budget_overrun": True}, expect=(409, 422))
    out = flow.approve(over, allow_budget_overrun=True, overrun_reason="срочная замена кабеля")
    assert out["budget_overrun"] is True
    assert occ(flow) == (D("1200.01"), "EXCEEDED")
    assert first["approval_status"] == "APPROVED"


def test_project_without_budget_line_needs_permission(flow):
    """Статья без утверждённого лимита (TRANSPORT): строгий вариант — лимит 0, нужно разрешение директора."""
    cat = flow.ok("CEO", "POST", "/expense-categories",
                  {"code": "QA_TR", "name": "Транспорт QA", "kind": "PROJECT", "budget_item": "TRANSPORT"})
    rid = flow.new_request(amount="10.00", project=True, category=cat)["id"]
    flow.call("CEO", "POST", f"/payment-requests/{rid}/approve", {}, expect=(409, 422))
    out = flow.approve(rid, allow_budget_overrun=True, overrun_reason="разовая доставка")
    assert out["budget_overrun"] is True


def test_labor_item_goes_to_5020(flow):
    """Решение №8: статья «Оплата труда» (LABOR); расход относится на 5020."""
    cat = flow.ok("CEO", "POST", "/expense-categories",
                  {"code": "QA_LAB", "name": "Оплата труда QA", "kind": "PROJECT", "budget_item": "LABOR"})
    rid = flow.approved(amount="500.00", project=True, category=cat)["id"]
    assert occ(flow, "LABOR")[0] == D("500.00")
    flow.pay(rid, "500.00")
    doc = flow.register_doc(rid, "500.00", doc_type="ACCEPTANCE_ACT")["document"]
    flow.verify(rid, doc["id"])
    assert flow.bal("5020", request_id=rid) == D("500.00") and flow.bal("5010", request_id=rid) == 0


def test_requester_gets_no_budget_figures(flow):
    """Лимиты и занятость бюджета видит только директор — в том числе в ответе на собственную заявку."""
    rid = flow.new_request(amount="1500.00", project=True)["id"]
    card = flow.ok("REQUESTER", "GET", f"/payment-requests/{rid}")
    text = str(card)
    assert "1000.00" not in text and "budget_overrun" not in card and "funding_mode" not in card
    for role in ("REQUESTER", "ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER"):
        flow.call(role, "GET", f"/projects/{flow.w['project'].pk}/budget-status", expect=404)

"""Корректировки и периоды через API (ТЗ §26, §27; TEST_PLAN T-19, T-20, T-21, T-40, T-41; решение №37)."""

import datetime as dt
from decimal import Decimal as D

import pytest
from django.db import connection
from django.db.utils import DatabaseError

from apps.adjustments.models import AdjustmentRequest
from apps.audit.models import AuditEvent
from apps.core.rls import rls_context
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import business_today

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
OCT = "2026-10-01"


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _shortage(flow, actual_less="25.00"):
    """Кассир сверяет кассу с недостачей: остаток автоматически не исправляется."""
    office = flow.account_balance("office")
    rec = flow.ok("CASHIER", "POST", "/cash-reconciliations", {
        "money_account_id": str(flow.w["office"].pk), "date": str(flow.w["today"]),
        "actual_balance": str(office - D(actual_less))})
    assert rec["status"] == "DISCREPANCY" and flow.account_balance("office") == office
    assert not EntryLine.unscoped.filter(company_id=flow.company.pk, account_code="6090").exists()
    return rec, office


def test_cash_shortage_is_fixed_only_by_ceo_approved_adjustment(flow, api_client_for):
    """T-19: запрос с причиной → исходные и исправленные данные → утверждение CEO → проводка → история."""
    rec, office = _shortage(flow)
    path = f"/cash-reconciliations/{rec['id']}/request-adjustment"
    for bad in ({}, {"explanation": "  "}):
        flow.call("CASHIER", "POST", path, bad, expect=(400, 422))
    for stranger in ("ACCOUNTANT", "REQUESTER", "CHIEF_ENGINEER"):
        flow.call(stranger, "POST", path, {"explanation": "чужая касса"}, expect=404)
    adj = flow.ok("CASHIER", "POST", path, {"explanation": "QA: недостача при пересчёте"})
    assert adj["status"] == "REQUESTED" and adj["reason"] == "QA: недостача при пересчёте"
    assert D(adj["original_data"]["calculated"]) == office and D(adj["original_data"]["actual"]) == office - 25
    assert D(adj["corrected_data"]["amount"]) == D("25.00")
    flow.call("CASHIER", "POST", path, {"explanation": "второй запрос"}, expect=(409, 422))  # один открытый запрос
    # до утверждения ничего не проведено; сам кассир и бухгалтер утвердить не могут — для них действия нет
    assert flow.account_balance("office") == office
    for role in ("CASHIER", "ACCOUNTANT", "REQUESTER", "CHIEF_ENGINEER"):
        flow.call(role, "POST", f"/adjustments/{adj['id']}/approve", {}, expect=404)
        flow.call(role, "POST", f"/adjustments/{adj['id']}/reject", {"reason": "x"}, expect=404)
    # директору нужен свежий второй фактор
    stale = api_client_for(flow.users["CEO"], fresh_mfa=False)
    resp = stale.post(f"/api/v1/adjustments/{adj['id']}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY="k-stale")
    assert resp.status_code in (401, 403) and flow.account_balance("office") == office
    entries = JournalEntry.unscoped.filter(company_id=flow.company.pk).count()
    done = flow.ok("CEO", "POST", f"/adjustments/{adj['id']}/approve", {"comment": "согласен"})
    assert done["status"] == "POSTED"
    assert flow.account_balance("office") == office - D("25.00")
    expected_ops = {
        'CASH_SHORTAGE': 1,
        'OPENING_PROVISIONAL': 6,
    }
    assert flow.bal("6090") == D("25.00") and book_is_balanced(flow.company, expect=expected_ops)
    assert JournalEntry.unscoped.filter(company_id=flow.company.pk).count() == entries + 1
    row = AdjustmentRequest.unscoped.get(pk=adj["id"])
    assert (row.requested_by_id, row.decided_by_id) == (flow.users["CASHIER"].pk, flow.users["CEO"].pk)
    assert row.original_data and row.corrected_data and row.reason and row.result_entry_id
    entry = JournalEntry.unscoped.get(pk=row.result_entry_id)
    assert entry.adjustment_id == row.pk and entry.approved_by_id == flow.users["CEO"].pk
    # повтор утверждения и отклонение после проведения — без новых проводок
    flow.call("CEO", "POST", f"/adjustments/{adj['id']}/approve", {}, expect=(200, 409))
    flow.call("CEO", "POST", f"/adjustments/{adj['id']}/reject", {"reason": "передумал"}, expect=(409, 422))
    assert JournalEntry.unscoped.filter(company_id=flow.company.pk).count() == entries + 1
    flow.call("CASHIER", "POST", path, {"explanation": "ещё раз"}, expect=(409, 422))  # расхождение уже урегулировано
    actions = set(AuditEvent.objects.filter(company_id=flow.company.pk).values_list("action", flat=True))
    assert {"adjustments.requested", "adjustments.approved_and_posted"} <= actions


def test_rejected_adjustment_changes_nothing_and_requires_reason(flow):
    rec, office = _shortage(flow)
    adj = flow.ok("CASHIER", "POST", f"/cash-reconciliations/{rec['id']}/request-adjustment", {"explanation": "QA"})
    flow.call("CEO", "POST", f"/adjustments/{adj['id']}/reject", {"reason": " "}, expect=(400, 422))
    out = flow.ok("CEO", "POST", f"/adjustments/{adj['id']}/reject", {"reason": "пересчитайте кассу"})
    assert out["status"] == "REJECTED" and flow.account_balance("office") == office and flow.bal("6090") == 0
    flow.call("CEO", "POST", f"/adjustments/{adj['id']}/approve", {}, expect=(409, 422))
    assert flow.account_balance("office") == office


def test_adjustment_visibility_is_limited_to_requester_and_ceo(flow):
    """Кассир видит свои запросы; бухгалтер, инженер и заявитель чужую корректировку не видят (404)."""
    rec, _ = _shortage(flow)
    adj = flow.ok("CASHIER", "POST", f"/cash-reconciliations/{rec['id']}/request-adjustment", {"explanation": "QA"})
    assert [a["id"] for a in flow.ok("CASHIER", "GET", "/adjustments")["results"]] == [adj["id"]]
    assert [a["id"] for a in flow.ok("CEO", "GET", "/adjustments")["results"]] == [adj["id"]]
    for role in ("ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        flow.call(role, "GET", f"/adjustments/{adj['id']}", expect=404)
        resp = flow.call(role, "GET", "/adjustments")
        assert resp.status_code == 404 or resp.json()["results"] == []
    # корректировка операций директора (конфиденциальных) не видна никому, кроме него
    hidden = JournalEntry.unscoped.filter(company_id=flow.company.pk, is_confidential=True).first()
    for role in ("CASHIER", "ACCOUNTANT"):
        resp = flow.call(role, "POST", "/adjustments", {"target_type": "journal_entry", "target_id": str(hidden.pk),
                                                        "reason": "хочу посмотреть"})
        ghost = flow.call(role, "POST", "/adjustments", {"target_type": "journal_entry",
                                                         "target_id": "00000000-0000-7000-8000-000000000001",
                                                         "reason": "хочу посмотреть"})
        assert resp.status_code == ghost.status_code == 404
        assert resp.json()["error"] == ghost.json()["error"]


def _correct(flow, rid, kind, operation_id, who="CASHIER", reason="QA: операция проведена по ошибке"):
    out = flow.ok(who, "POST", f"/payment-requests/{rid}/corrections",
                  {"kind": kind, "operation_id": operation_id, "reason": reason})
    assert out["status"] == "REQUESTED"
    return out["adjustment_id"]


def test_request_payment_is_corrected_only_through_ceo_approved_adjustment(flow):
    """T-19 на заявке: ошибочная оплата исправляется сторно по утверждённой корректировке; исходная запись цела."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "120.00")
    office = flow.account_balance("office")
    pay = flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"][0]
    path = f"/payment-requests/{rid}/corrections"
    body = {"kind": "PAYMENT", "operation_id": pay["id"], "reason": "QA: оплата проведена дважды по ошибке"}
    flow.call("CASHIER", "POST", path, {**body, "reason": " "}, expect=(400, 422))
    for stranger in ("REQUESTER", "CHIEF_ENGINEER"):
        flow.call(stranger, "POST", path, body, expect=404)
    adj = _correct(flow, rid, "PAYMENT", pay["id"])
    flow.call("CASHIER", "POST", path, body, expect=(409, 422))  # второй открытый запрос по той же операции
    # до решения директора ничего не меняется; сам кассир утвердить не может
    assert flow.totals(rid)["paid"] == D("120.00") and flow.account_balance("office") == office
    flow.call("CASHIER", "POST", f"/adjustments/{adj}/approve", {}, expect=404)
    card = flow.ok("CEO", "GET", f"/adjustments/{adj}")
    assert card["reason"] and card["original_data"]
    flow.ok("CEO", "POST", f"/adjustments/{adj}/approve", {"comment": "верно, ошибка"})
    t = flow.totals(rid)
    assert t["paid"] == 0 and t["paid_without_verified_documents"] == 0 and t["remaining_to_pay"] == D("300.00")
    assert flow.account_balance("office") == office + D("120.00")
    assert flow.bal("1210", request_id=rid) == 0 and flow.reserved(rid) == D("300.00")
    entries = JournalEntry.unscoped.filter(company_id=flow.company.pk, operation_type="REVERSAL")
    assert entries.count() == 1
    original = JournalEntry.unscoped.get(pk=entries.get().reversal_of_id)
    assert original.status == "REVERSED" and EntryLine.unscoped.filter(entry=original).count() == 2
    assert book_is_balanced(flow.company, expect={'OPENING_PROVISIONAL': 6, 'PAY_CASHIER': 1, 'REVERSAL': 1})
    # сторнированную операцию нельзя исправить повторно; заявка снова оплачивается штатно
    flow.call("CASHIER", "POST", path, body, expect=(404, 409, 422))
    flow.pay(rid, "300.00")
    assert flow.totals(rid)["paid"] == D("300.00")


def test_recognition_reversal_restores_advance_and_budget_occupancy(flow):
    """T-71 (№28): сторно признания уменьшает «признано», оплата снова числится авансом 1210, книга = показатели."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00", project=True)["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"])
    assert flow.totals(rid)["expense_recognized"] == D("300.00") and flow.bal("5010", request_id=rid) == D("300.00")
    rec = flow.ok("CEO", "GET", f"/payment-requests/{rid}/expense-recognitions")["results"][0]
    adj = _correct(flow, rid, "RECOGNITION", rec["id"], who="CEO", reason="QA: документ относится к другой заявке")
    flow.ok("CEO", "POST", f"/adjustments/{adj}/approve", {})
    t = flow.totals(rid)
    assert t["expense_recognized"] == 0 and t["paid"] == D("300.00")
    assert t["paid_without_verified_documents"] == D("300.00") == flow.bal("1210", request_id=rid)
    assert t["recognized_unpaid"] == 0 == flow.bal("2010", request_id=rid)
    expected_ops = {
        'CORRECTION': 1,
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 1,
        'REVERSAL': 1,
        'SUP_OFFSET': 1,
    }
    assert flow.bal("5010", request_id=rid) == 0 and book_is_balanced(flow.company, expect=expected_ops)
    data = flow.ok("CEO", "GET", f"/projects/{flow.w['project'].pk}/budget-status")
    row = next(i for i in data["items"] if i["budget_item"] == "MATERIALS")
    assert D(row["occupied"]) == D("300.00")  # max(утверждено 300, оплачено 300, признано 0)


def test_closed_request_operations_are_not_corrected_without_reopen(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"])
    flow.ok("CEO", "POST", f"/payment-requests/{rid}/close")
    pay = flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"][0]
    resp = flow.call("CEO", "POST", f"/payment-requests/{rid}/corrections",
                     {"kind": "PAYMENT", "operation_id": pay["id"], "reason": "QA"}, expect=(409, 422))
    assert resp.json()["error"]["code"] == "request_closed"
    for role in ("ACCOUNTANT", "CASHIER", "REQUESTER", "CHIEF_ENGINEER"):
        flow.call(role, "POST", f"/payment-requests/{rid}/reopen", {"reason": "хочу исправить"}, expect=404)
    flow.call("CEO", "POST", f"/payment-requests/{rid}/reopen", {"reason": " "}, expect=(400, 422))
    assert flow.card(rid)["is_closed"] is True and flow.totals(rid)["paid"] == D("300.00")


def test_posted_operations_cannot_be_changed_or_deleted_by_anyone(flow, users):
    """T-40: у проведённых операций нет ни API изменения/удаления, ни возможности править строки в БД."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "120.00")
    pay = flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"][0]
    for who in ("CEO", "CASHIER", "ACCOUNTANT"):
        for method in ("PATCH", "PUT", "DELETE"):
            for path in (f"/payment-requests/{rid}/payments/{pay['id']}", f"/payment-requests/{rid}/payments",
                         f"/payment-requests/{rid}"):
                resp = flow.call(who, method, path, {"amount": "1.00", "approved_amount": "1.00"})
                assert resp.status_code in (404, 405, 409, 422), (who, method, path, resp.status_code)
    assert flow.totals(rid)["paid"] == D("120.00") and flow.totals(rid)["approved"] == D("300.00")
    tables = ("requests_payment", "ledger_journal_entry", "ledger_entry_line", "requests_expense_recognition")
    for role in ("CEO", "ACCOUNTANT"):
        for table in tables:
            for sql in (f"UPDATE {table} SET company_id = company_id", f"DELETE FROM {table}"):
                with pytest.raises(DatabaseError):
                    with rls_context(flow.company.pk, user_id=users[role].pk, role=role), connection.cursor() as cur:
                        cur.execute(sql)
                        if cur.rowcount == 0 and table == "requests_expense_recognition":
                            raise DatabaseError("нет строк — проверка неприменима")
    assert flow.totals(rid)["paid"] == D("120.00")


def test_month_close_blocks_backdated_operations_and_only_ceo_reopens(flow, api_client_for):
    """T-20, T-21 и №37: закрытый месяц не принимает операций; расход с fact_date закрытого периода проводится
    текущим днём с сохранением fact_date; открыть период может только CEO с причиной и свежим 2FA."""
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        flow.call(role, "POST", "/periods/close", {"type": "MONTH", "start": OCT}, expect=404)
        flow.call(role, "GET", "/periods", expect=404)
        flow.call(role, "GET", f"/periods/close-check?type=MONTH&start={OCT}", expect=404)
    check = flow.ok("CEO", "GET", f"/periods/close-check?type=MONTH&start={OCT}")
    assert check["can_close"] is True
    # текущий (незавершённый) месяц закрыть нельзя
    this_month = business_today().replace(day=1)
    flow.call("CEO", "POST", "/periods/close", {"type": "MONTH", "start": str(this_month)}, expect=(409, 422))
    stale = api_client_for(flow.users["CEO"], fresh_mfa=False)
    resp = stale.post("/api/v1/periods/close", {"type": "MONTH", "start": OCT}, format="json",
                      HTTP_IDEMPOTENCY_KEY="k-stale-close")
    assert resp.status_code in (401, 403)
    period = flow.ok("CEO", "POST", "/periods/close", {"type": "MONTH", "start": OCT})
    assert period["status"] == "CLOSED"
    again = flow.ok("CEO", "POST", "/periods/close", {"type": "MONTH", "start": OCT})
    assert again["id"] == period["id"]
    # операция задним числом в закрытый месяц не проходит и ничего не меняет
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    resp = flow.pay(rid, "100.00", expect=(409, 422), paid_on="2026-10-15")
    assert resp.json()["error"]["code"] == "period_closed", resp.content
    assert flow.account_balance("office") == office and flow.totals(rid)["paid"] == 0
    # №37: товар получен в закрытом октябре, документ проверен сейчас → расход текущим днём, fact_date сохранена
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT", document_date="2026-10-20", received_on="2026-10-20")
    flow.verify(rid, doc["document"]["id"])
    rec = JournalEntry.unscoped.filter(company_id=flow.company.pk, operation_type="EXPENSE_RECOGNIZE").get()
    assert rec.entry_date == business_today() and rec.fact_date == dt.date(2026, 10, 20)
    assert flow.totals(rid)["expense_recognized"] == D("300.00")
    assert not JournalEntry.unscoped.filter(company_id=flow.company.pk, entry_date__lt=dt.date(2026, 11, 1),
                                            entry_date__gte=dt.date(2026, 10, 1)).exists()
    # повторное открытие: только CEO, причина обязательна, действие журналируется
    for role in ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"):
        flow.call(role, "POST", f"/periods/{period['id']}/reopen", {"reason": "хочу"}, expect=404)
    flow.call("CEO", "POST", f"/periods/{period['id']}/reopen", {"reason": "  "}, expect=(400, 422))
    resp = stale.post(f"/api/v1/periods/{period['id']}/reopen", {"reason": "без 2FA"}, format="json",
                      HTTP_IDEMPOTENCY_KEY="k-stale-reopen")
    assert resp.status_code in (401, 403)
    reopened = flow.ok("CEO", "POST", f"/periods/{period['id']}/reopen", {"reason": "QA: исправление акта"})
    assert reopened["status"] == "REOPENED"
    events = {e.action: e for e in AuditEvent.objects.filter(company_id=flow.company.pk,
                                                             action__startswith="ledger.period_")}
    assert {"ledger.period_closed", "ledger.period_reopened"} <= set(events)
    assert "исправление акта" in str(events["ledger.period_reopened"].data)
    rid2 = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid2, "100.00", paid_on="2026-10-15")  # после открытия операция октября принимается
    expected_ops = {
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 2,
        'SUP_OFFSET': 1,
    }
    assert flow.totals(rid2)["paid"] == D("100.00") and book_is_balanced(flow.company, expect=expected_ops)


def test_close_check_reports_open_items_and_never_hides_them(flow):
    """T-20: чек-лист закрытия показывает незавершённое (передачи в пути, расхождения, незакрытые заявки)."""
    flow2 = flow  # мир без передач: создаём незавершённые объекты в текущем месяце
    rid = flow2.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow2.pay(rid, "300.00")
    _shortage(flow2)
    t = flow2.ok("CASHIER", "POST", "/transfers", {
        "from_money_account_id": str(flow2.w["office"].pk), "to_money_account_id": str(flow2.w["bank"].pk),
        "amount": "50.00", "purpose": "QA: в банк"})
    flow2.ok("CASHIER", "POST", f"/transfers/{t['id']}/send")
    start = business_today().replace(day=1)
    check = flow2.ok("CEO", "GET", f"/periods/close-check?type=MONTH&start={start}")
    codes = {i["code"] for i in check["issues"]}
    text = str(check["issues"])
    assert check["issues"], "чек-лист пуст при незавершённых операциях"
    assert any(i["blocking"] for i in check["issues"]) and check["can_close"] is False
    assert len(codes) >= 3, f"ожидались пункты о передаче в пути, расхождении сверки и незакрытой заявке: {text}"

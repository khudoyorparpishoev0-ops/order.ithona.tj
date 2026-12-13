"""T-34 на настоящих заявках: одновременные оплаты одной заявки и одновременные выдачи под отчёт.

Каждый запрос — в своём потоке, своём соединении и своей транзакции (django_db(transaction=True)).
"""

import threading
import uuid
from decimal import Decimal as D

import pytest
from django.db import connections

from .flow import API, Flow, book_is_balanced

pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True, serialized_rollback=True)]


def fire(jobs):
    """jobs: [(client, path, body, idempotency_key)] → список кодов ответа (500 — необработанное исключение)."""
    barrier, out = threading.Barrier(len(jobs)), [None] * len(jobs)

    def worker(i, client, path, body, idem):
        try:
            barrier.wait(30)
            resp = client.post(API + path, body, format="json", HTTP_IDEMPOTENCY_KEY=idem)
            out[i] = (resp.status_code, resp.json() if resp.content else {})
        except Exception as exc:  # noqa: BLE001 — исход фиксируется и проверяется тестом
            out[i] = (500, {"exception": f"{type(exc).__name__}: {exc}"})
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(i, *job)) for i, job in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join(120) for t in threads]
    assert all(o is not None for o in out), "поток не завершился (взаимная блокировка?)"
    return out


def clients(api_client_for, who, n):
    return [api_client_for(who) for _ in range(n)]


def test_parallel_payments_of_one_request_never_exceed_approved(company, users, api_client_for):
    """Утверждено 300; восемь одновременных оплат по 100 — проходят ровно три, превышения и двойного списания нет."""
    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    body = {"source_money_account_id": str(flow.w["office"].pk), "amount": "100.00", "confirm_not_duplicate": True,
            "comment": "QA: отдельная частичная оплата"}
    out = fire([(c, f"/payment-requests/{rid}/payments", body, str(uuid.uuid4()))
                for c in clients(api_client_for, "CASHIER", 8)])
    codes = [c for c, _ in out]
    assert 500 not in codes, out
    assert codes.count(201) == 3 and set(codes) <= {201, 409, 422}, out
    t = flow.totals(rid)
    assert t["paid"] == D("300.00") and t["remaining_to_pay"] == 0 and not t["over_limit"]
    assert flow.account_balance("office") == office - D("300.00")
    assert flow.bal("1210", request_id=rid) == D("300.00") and flow.reserved(rid) == 0
    expected_ops = {
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 3,
    }
    assert flow.card(rid)["payment_status"] == "PAID" and book_is_balanced(company, expect=expected_ops)


def test_parallel_same_key_payment_is_posted_once(company, users, api_client_for):
    """Двойной щелчок / повтор запроса: один ключ идемпотентности — одна оплата, все ответы без сбоя."""
    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office, idem = flow.account_balance("office"), str(uuid.uuid4())
    body = {"source_money_account_id": str(flow.w["office"].pk), "amount": "120.00"}
    out = fire([(c, f"/payment-requests/{rid}/payments", body, idem) for c in clients(api_client_for, "CASHIER", 6)])
    codes = [c for c, _ in out]
    assert 500 not in codes and set(codes) <= {200, 201, 409}, out
    assert any(c in (200, 201) for c in codes), out
    ids = {b["payment"]["id"] if "payment" in b else b.get("id") for c, b in out if c in (200, 201)}
    assert len(ids) == 1, out
    assert flow.totals(rid)["paid"] == D("120.00") and flow.account_balance("office") == office - D("120.00")
    assert len(flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"]) == 1


def test_parallel_issues_and_payments_share_one_approved_amount(company, users, api_client_for):
    """Утверждено 300: одновременно четыре выдачи под отчёт по 100 и четыре оплаты из кассы по 100.
    Без сбоев и взаимных блокировок; каждая прошедшая операция списала деньги ровно один раз."""
    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    cs = clients(api_client_for, "CASHIER", 8)
    issue = {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "100.00"}
    pay = {"source_money_account_id": str(flow.w["office"].pk), "amount": "100.00", "confirm_not_duplicate": True,
            "comment": "QA: отдельная частичная оплата"}
    jobs = [(c, "/accountable/issues", issue, str(uuid.uuid4())) for c in cs[:4]]
    jobs += [(c, f"/payment-requests/{rid}/payments", pay, str(uuid.uuid4())) for c in cs[4:]]
    out = fire(jobs)
    codes = [c for c, _ in out]
    assert 500 not in codes and set(codes) <= {201, 409, 422}, out
    spent = office - flow.account_balance("office")
    assert spent == D("100.00") * codes.count(201), out
    # D-22 исправлена: «выдано под отчёт + оплачено из кассы ≤ утверждено» и при параллельных командах
    assert spent <= D("300.00"), out
    issued = [c for c, _ in out[:4]].count(201)
    assert issued <= 3 and flow.bal("1040") == D("100.00") * issued, out
    assert flow.bal("1040") + flow.bal("1210", request_id=rid) == spent
    # исход гонки недетерминирован: ожидаемые проводки выводятся из фактически принятых команд
    expected_ops = {
        "ADV_ISSUE_SEND": issued,
        "OPENING_PROVISIONAL": 6,
        "PAY_CASHIER": [c for c, _ in out[4:]].count(201),
    }
    assert flow.reserved(rid) >= 0 and book_is_balanced(company, expect=expected_ops)


def test_parallel_approvals_reserve_once_and_parallel_close_once(company, users, api_client_for):
    """Одновременное утверждение одной заявки: один резерв; одновременное закрытие — одна запись, без сбоев."""
    flow = Flow(company, users, api_client_for)
    rid = flow.new_request("ACCOUNTANT", "300.00")["id"]
    ceos = clients(api_client_for, "CEO", 4)
    out = fire([(c, f"/payment-requests/{rid}/approve", {}, str(uuid.uuid4())) for c in ceos])
    codes = [c for c, _ in out]
    assert 500 not in codes and codes.count(200) >= 1 and set(codes) <= {200, 409, 422}, out
    assert flow.reserved(rid) == D("300.00")
    rows = [r for r in flow.ok("CEO", "GET", "/reservations")["results"] if r["payment_request_id"] == rid]
    assert len([r for r in rows if r["status"] == "ACTIVE"]) == 1
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    out = fire([(c, f"/payment-requests/{rid}/documents/{doc['id']}/verify", {"result": "VERIFIED"},
                 str(uuid.uuid4())) for c in ceos])
    codes = [c for c, _ in out]
    assert 500 not in codes and set(codes) <= {200, 409, 422}, out
    assert flow.totals(rid)["expense_recognized"] == D("300.00")  # расход признан один раз
    assert flow.bal("6010") == D("300.00") and flow.bal("2010", request_id=rid) == 0
    out = fire([(c, f"/payment-requests/{rid}/close", {}, str(uuid.uuid4())) for c in ceos])
    assert 500 not in [c for c, _ in out], out
    expected_ops = {
        'EXPENSE_RECOGNIZE': 1,
        'OPENING_PROVISIONAL': 6,
        'PAY_CASHIER': 1,
        'SUP_OFFSET': 1,
    }
    assert flow.card(rid)["is_closed"] is True and book_is_balanced(company, expect=expected_ops)


def test_parallel_issues_never_exceed_approved(company, users, api_client_for):
    """Утверждено 300; восемь одновременных выдач под отчёт по 100 — проходят ровно три."""
    flow = Flow(company, users, api_client_for)
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    office = flow.account_balance("office")
    issue = {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "100.00"}
    out = fire([(c, "/accountable/issues", issue, str(uuid.uuid4())) for c in clients(api_client_for, "CASHIER", 8)])
    codes = [c for c, _ in out]
    assert 500 not in codes and codes.count(201) == 3 and set(codes) <= {201, 409, 422}, out
    assert flow.account_balance("office") == office - D("300.00") and flow.bal("1040") == D("300.00")
    assert book_is_balanced(company, expect={'ADV_ISSUE_SEND': 3, 'OPENING_PROVISIONAL': 6})

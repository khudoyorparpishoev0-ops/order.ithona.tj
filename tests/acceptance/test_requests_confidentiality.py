"""Конфиденциальность заявок, документов и подотчёта (ТЗ §10, §5 команды директора; TEST_PLAN T-31, T-39, T-45).

Не-CEO не должен получить ничего о счетах 1005/1010, поступлениях и общем балансе — ни через карточку,
ни через список, печатную форму, ошибки, счётчики или прямые ссылки на файлы. Заявитель видит только своё.
"""

import json
import re
from decimal import Decimal as D

import pytest
from security.world import HOME_AMOUNT, NOBODY, ONHAND_AMOUNT, strip_volatile

from .flow import Flow, pdf

pytestmark = pytest.mark.django_db
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
SECRET_WORDS = ("Секретн", "QA-1005", "QA-1010", "HOME_CASH", "CEO_ON_HAND", "домашн", "Домашн")


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def _leaks(flow, text: str) -> list[str]:
    hidden_ids = [str(flow.w[k].pk) for k in ("onhand", "home", "home_usd")]
    amounts = [str(HOME_AMOUNT), str(ONHAND_AMOUNT), "777123", "50321"]
    return [s for s in (*SECRET_WORDS, *hidden_ids, *amounts) if s in text]


def _ceo_pays_from_home(flow, who="REQUESTER", amount="300.00"):
    rid = flow.approved(who=who, amount=amount)["id"]
    flow.pay(rid, amount, who="CEO", account="home")
    return rid


def test_payment_from_home_cash_hides_source_from_requester(flow):
    """Директор оплатил заявку из домашней кассы: автор видит факт оплаты, но не источник."""
    rid = _ceo_pays_from_home(flow)
    assert flow.totals(rid, "REQUESTER")["paid"] == D("300.00")
    for path in (f"/payment-requests/{rid}", f"/payment-requests/{rid}/payments", "/payment-requests",
                 f"/payment-requests/{rid}/print", f"/payment-requests/{rid}/documents"):
        resp = flow.call("REQUESTER", "GET", path, expect=200)
        leaks = _leaks(flow, resp.content.decode())
        assert not leaks, f"{path}: утечка {leaks}"
    # строка оплаты из конфиденциального счёта автору не показывается вовсе (скрыта RLS), сумма — в показателях
    for pay in flow.ok("REQUESTER", "GET", f"/payment-requests/{rid}/payments")["results"]:
        assert "source_money_account_id" not in pay and "source_kind" not in pay and "journal_entry_id" not in pay
    ceo_pay = flow.ok("CEO", "GET", f"/payment-requests/{rid}/payments")["results"][0]
    assert ceo_pay["source_kind"] == "HOME_CASH"


def test_payment_row_from_confidential_account_hidden_at_db_level(flow, users):
    from django.db import connection

    from apps.core.rls import rls_context

    rid = _ceo_pays_from_home(flow)
    for role in NON_CEO:
        with rls_context(flow.company.pk, user_id=users[role].pk, role=role), connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM requests_payment WHERE request_id = %s", [rid])
            assert cur.fetchone()[0] == 0, f"{role} читает строку конфиденциальной оплаты прямым SQL"
            cur.execute("SELECT count(*) FROM ledger_entry_line WHERE payment_request_id = %s AND "
                        "money_account_id = %s", [rid, flow.w["home"].pk])
            assert cur.fetchone()[0] == 0


@pytest.mark.parametrize("role", ("CASHIER", "ACCOUNTANT", "REQUESTER", "CHIEF_ENGINEER"))
def test_non_ceo_cannot_pay_from_or_learn_about_ceo_accounts(flow, role):
    """Одинаковый отказ на счёт директора и на несуществующий счёт: существование не раскрывается."""
    rid = flow.approved(who="ACCOUNTANT" if role == "ACCOUNTANT" else "REQUESTER", amount="300.00")["id"]
    answers = []
    for account_id in (str(flow.w["home"].pk), str(flow.w["onhand"].pk), NOBODY):
        resp = flow.call(role, "POST", f"/payment-requests/{rid}/payments",
                         {"source_money_account_id": account_id, "amount": "10.00"})
        assert resp.status_code == 404, (role, resp.status_code, resp.content)
        assert not _leaks(flow, resp.content.decode())
        answers.append(strip_volatile(resp.json()))
    assert answers[0] == answers[1] == answers[2]
    assert flow.totals(rid)["paid"] == 0


def test_requester_sees_only_own_requests_everywhere(flow, users):
    from backend_fixtures import make_user

    other = make_user(flow.company, "REQUESTER", email="second-requester@example.test")
    mine = flow.approved(amount="300.00")["id"]
    theirs = flow.approved(who=other, amount="444.44")["id"]
    flow.pay(theirs, "444.44")
    doc = flow.register_doc(theirs, "444.44", who=other)["document"]
    listed = flow.ok("REQUESTER", "GET", "/payment-requests")["results"]
    assert [r["id"] for r in listed] == [mine]
    probes = [
        ("GET", f"/payment-requests/{theirs}"), ("GET", f"/payment-requests/{theirs}/print"),
        ("GET", f"/payment-requests/{theirs}/payments"), ("GET", f"/payment-requests/{theirs}/documents"),
        ("GET", f"/payment-requests/{theirs}/expense-recognitions"), ("GET", f"/payment-requests/{theirs}/close-check"),
        ("GET", f"/payment-requests/{theirs}/supplier-refunds"),
        ("PATCH", f"/payment-requests/{theirs}"), ("POST", f"/payment-requests/{theirs}/submit"),
        ("POST", f"/payment-requests/{theirs}/withdraw"), ("POST", f"/payment-requests/{theirs}/cancel"),
        ("POST", f"/payment-requests/{theirs}/documents"),
        ("POST", f"/payment-requests/{theirs}/documents/{doc['id']}/verify"),
        ("POST", f"/payment-requests/{theirs}/close"),
    ]
    for method, path in probes:
        body = {"result": "VERIFIED", "reason": "x", "purpose": "взлом", "amount": "1.00", "doc_type": "WAYBILL",
                "document_date": "2026-12-01", "file_ids": [NOBODY]}
        real = flow.call("REQUESTER", method, path, body)
        ghost = flow.call("REQUESTER", method, path.replace(theirs, NOBODY), body)
        assert real.status_code == 404, (method, path, real.status_code, real.content[:200])
        assert strip_volatile(real.json()) == strip_volatile(ghost.json()), f"{method} {path}: чужое ≠ несуществующее"
        assert "444.44" not in real.content.decode()
    # фильтры и счётчики списка не выдают чужие заявки
    for query in ("?approval_status=APPROVED", "?payment_status=PAID", "?is_closed=false"):
        rows = flow.ok("REQUESTER", "GET", "/payment-requests" + query)["results"]
        assert all(r["id"] == mine for r in rows)
    assert flow.card(theirs)["purpose"] == "QA: закупка кабеля"  # чужая заявка не изменена


def test_requester_and_engineer_get_only_basic_totals(flow):
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    card = flow.ok("REQUESTER", "GET", f"/payment-requests/{rid}")
    assert set(card["totals"]) == {"approved", "paid", "remaining_to_pay"}
    for key in ("has_over_limit", "funding_mode", "budget_overrun", "can_self_close"):
        assert key not in card
    flow.call("REQUESTER", "GET", f"/payment-requests/{rid}/expense-recognitions", expect=404)
    flow.call("REQUESTER", "GET", f"/payment-requests/{rid}/close-check", expect=404)


def test_print_form_respects_role_and_escapes_html(flow):
    rid = flow.new_request(purpose='<script>alert("x")</script> кабель')["id"]
    flow.approve(rid)
    flow.pay(rid, "300.00", who="CEO", account="onhand")
    resp = flow.call("REQUESTER", "GET", f"/payment-requests/{rid}/print", expect=200)
    html = resp.content.decode()
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert not _leaks(flow, html)
    assert resp["Cache-Control"] == "no-store"
    for role in ("CHIEF_ENGINEER",):
        flow.call(role, "GET", f"/payment-requests/{rid}/print", expect=404)


def test_error_messages_do_not_reveal_free_funds_or_balances(flow):
    """Отказы (нехватка средств в кассе, превышение) не должны нести суммы остатков."""
    rid = flow.approved(who="ACCOUNTANT", amount="15000.00")["id"]
    resp = flow.pay(rid, "15000.00", expect=(409, 422))  # в офисной кассе 10 000
    text = resp.content.decode()
    assert not re.search(r"10\s?000|857\s?\d{3}|777\s?123", text), text
    assert not _leaks(flow, text)
    # бухгалтер через банк: остаток банка (20 000) не раскрывается
    big = flow.approved(who="ACCOUNTANT", amount="25000.00", approve={"allow_unfunded": False})["id"]
    resp = flow.pay(big, "25000.00", who="ACCOUNTANT", account="bank", expect=(409, 422))
    assert not re.search(r"20\s?000", resp.content.decode()), resp.content.decode()


def test_non_ceo_never_gets_funding_or_reservation_details(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    for role in NON_CEO:
        flow.call(role, "GET", "/reservations", expect=404)
        flow.call(role, "GET", "/treasury/summary", expect=404)
    for role in ("ACCOUNTANT", "CASHIER"):
        card = flow.ok(role, "GET", f"/payment-requests/{rid}")
        assert "funding_mode" not in card and "budget_overrun" not in card
        assert not _leaks(flow, json.dumps(card, ensure_ascii=False))


def test_other_company_gets_404_for_requests_documents_and_files(flow, other_company, api_client_for):
    from backend_fixtures import client_for, make_user

    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00")["document"]
    file_id = doc["files"][0]["id"]
    stranger = client_for(make_user(other_company, "CEO", email="foreign-ceo@example.test"))
    for path in (f"/payment-requests/{rid}", f"/payment-requests/{rid}/payments", f"/payment-requests/{rid}/print",
                 f"/payment-requests/{rid}/documents", f"/documents/files/{file_id}",
                 f"/documents/files/{file_id}/content"):
        resp = stranger.get("/api/v1" + path)
        assert resp.status_code == 404, (path, resp.status_code)
    assert stranger.get("/api/v1/payment-requests").json()["results"] == []
    resp = stranger.post(f"/api/v1/payment-requests/{rid}/approve", {}, format="json", HTTP_IDEMPOTENCY_KEY="x1")
    assert resp.status_code == 404
    resp = stranger.post(f"/api/v1/documents/files/{file_id}/link", {}, format="json")
    assert resp.status_code == 404


def test_document_files_follow_request_visibility_and_links_are_personal(flow, users):
    """T-45: файл документа доступен только тем, кто видит заявку; одноразовая ссылка — только её владельцу."""
    from backend_fixtures import make_user

    other = make_user(flow.company, "REQUESTER", email="third-requester@example.test")
    rid = flow.approved(amount="300.00")["id"]
    flow.pay(rid, "300.00")
    content = pdf("secret-waybill-content")
    up = flow.upload("REQUESTER", content)
    doc = flow.register_doc(rid, "300.00", file_ids=[up["id"]])["document"]
    file_id = doc["files"][0]["id"]
    assert file_id == up["id"]
    own = flow.call("REQUESTER", "GET", f"/documents/files/{file_id}/content", expect=200)
    assert own.content == content and "attachment" in own["Content-Disposition"]
    assert flow.call("CEO", "GET", f"/documents/files/{file_id}/content", expect=200).content == content
    for who in (other, "CHIEF_ENGINEER", "ACCOUNTANT"):
        for path in (f"/documents/files/{file_id}", f"/documents/files/{file_id}/content"):
            flow.call(who, "GET", path, expect=404)
        flow.call(who, "POST", f"/documents/files/{file_id}/link", expect=404)
        flow.call(who, "DELETE", f"/documents/files/{file_id}", expect=404)
    link = flow.ok("REQUESTER", "POST", f"/documents/files/{file_id}/link")
    path = link["url"].replace("/api/v1", "")
    flow.call(other, "GET", path, expect=404)  # чужая ссылка не работает
    assert flow.call("REQUESTER", "GET", path, expect=200).content == content
    flow.call("REQUESTER", "GET", path, expect=(404, 410))  # одноразовая


def test_server_ignores_client_supplied_hash_and_foreign_files(flow, users):
    """Клиент не может подставить чужой файл или собственную «контрольную сумму»."""
    from backend_fixtures import make_user

    other = make_user(flow.company, "REQUESTER", email="fourth-requester@example.test")
    rid = flow.approved(amount="300.00")["id"]
    foreign = flow.upload(other)
    flow.register_doc(rid, "300.00", file_ids=[foreign["id"]], expect=404)
    flow.register_doc(rid, "300.00", file_ids=[NOBODY], expect=404)
    flow.register_doc(rid, "300.00", file_ids=[], expect=(400, 422))
    up = flow.upload("REQUESTER")
    out = flow.register_doc(rid, "300.00", file_ids=[up["id"]], file_sha256="0" * 64, document_id=NOBODY)
    from apps.documents.models import StoredFile

    stored = StoredFile.unscoped.get(pk=up["id"]) if hasattr(StoredFile, "unscoped") else StoredFile.objects.get(
        pk=up["id"])
    assert stored.sha256 == up["sha256"] != "0" * 64
    assert out["document"]["files"][0]["id"] == up["id"]


def test_duplicate_waybill_blocked_across_requests_without_details(flow, users):
    """T-12: повторная накладная (тот же скан) в другой заявке блокируется; подробности первой не раскрываются."""
    from backend_fixtures import make_user

    other = make_user(flow.company, "REQUESTER", email="fifth-requester@example.test")
    first = flow.approved(amount="300.00")["id"]
    second = flow.approved(who=other, amount="300.00")["id"]
    scan = pdf("one-and-the-same-waybill")
    flow.register_doc(first, "300.00", file_ids=[flow.upload("REQUESTER", scan)["id"]], number="Н-777")
    resp = flow.register_doc(second, "300.00", who=other, file_ids=[flow.upload(other, scan)["id"]],
                             number="Н-778", expect=(409, 422))
    text = resp.content.decode()
    assert first not in text and "Н-777" not in text
    # тот же номер и дата у того же поставщика с другим сканом — тоже дубликат
    resp = flow.register_doc(second, "300.00", who=other, number="н-777", expect=(409, 422))
    assert first not in resp.content.decode()
    assert flow.totals(second)["documents_pending_verification"] == 0


def test_one_document_cannot_be_allocated_beyond_its_amount(flow):
    """ТЗ §14: один документ распределяется между заявками только в пределах своей суммы."""
    a = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    b = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    first = flow.register_doc(a, "200.00", who="ACCOUNTANT", document_amount="500.00")["document"]
    src = first["source_document_id"]
    ok = flow.ok("ACCOUNTANT", "POST", f"/payment-requests/{b}/documents", {"source_document_id": src,
                                                                           "amount": "300.00"})
    assert ok["document"]["amount"] == "300.00"
    c = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.call("ACCOUNTANT", "POST", f"/payment-requests/{c}/documents",
              {"source_document_id": src, "amount": "0.01"}, expect=(409, 422))


@pytest.mark.xfail(
    strict=True,
    reason="AUDIT_FINDINGS D-24: скан зарегистрированного документа удаляется до проверки, "
    "после чего расход признаётся по документу без файла",
)
def test_scan_of_registered_document_cannot_vanish_before_verification(flow):
    """ТЗ §14, RBAC «Документы: удалить — никто»: расход нельзя признать по документу, скан которого удалён."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    file_id = doc["files"][0]["id"]
    deleted = flow.call("ACCOUNTANT", "DELETE", f"/documents/files/{file_id}")
    if deleted.status_code in (403, 404, 409, 422):
        return  # удаление запрещено — требование выполнено
    resp = flow.verify(rid, doc["id"], expect=tuple(range(200, 500)))
    assert resp.status_code in (409, 422), "расход признан по документу без файла"
    assert flow.totals(rid)["expense_recognized"] == 0


def test_verified_document_scan_is_never_deleted(flow):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"])
    for who in ("ACCOUNTANT", "CEO"):
        flow.call(who, "DELETE", f"/documents/files/{doc['files'][0]['id']}", expect=(403, 404, 409))
    assert flow.call("CEO", "GET", f"/documents/files/{doc['files'][0]['id']}/content", expect=200).content


def test_cashier_sees_only_approved_requests_and_accountant_only_own_or_assigned(flow):
    """RBAC §3.3: кассир читает только утверждённые к оплате заявки; бухгалтер — свои и назначенные."""
    draft = flow.new_request("REQUESTER", "300.00", submit=False)["id"]
    submitted = flow.new_request("REQUESTER", "300.00")["id"]
    rejected = flow.new_request("REQUESTER", "300.00")["id"]
    flow.ok("CEO", "POST", f"/payment-requests/{rejected}/reject", {"reason": "не нужно"})
    approved = flow.approved(amount="300.00")["id"]
    seen = {r["id"] for r in flow.ok("CASHIER", "GET", "/payment-requests")["results"]}
    assert seen == {approved}
    for rid in (draft, submitted, rejected):
        flow.call("CASHIER", "GET", f"/payment-requests/{rid}", expect=404)
        flow.call("CASHIER", "GET", f"/payment-requests/{rid}/print", expect=404)
        flow.call("CASHIER", "POST", f"/payment-requests/{rid}/payments",
                  {"source_money_account_id": str(flow.w["office"].pk), "amount": "1.00"}, expect=404)
    # бухгалтер чужую заявку не видит, пока директор не назначит его ответственным
    assert flow.ok("ACCOUNTANT", "GET", "/payment-requests")["results"] == []
    flow.call("ACCOUNTANT", "GET", f"/payment-requests/{approved}", expect=404)
    flow.ok("CEO", "POST", f"/payment-requests/{approved}/assign",
            {"responsible_id": str(flow.users["ACCOUNTANT"].pk)})
    assert [r["id"] for r in flow.ok("ACCOUNTANT", "GET", "/payment-requests")["results"]] == [approved]
    # черновик заявителя не виден даже директору до отправки? — нет: директор видит все отправленные заявки
    ceo_seen = {r["id"] for r in flow.ok("CEO", "GET", "/payment-requests")["results"]}
    assert {submitted, rejected, approved} <= ceo_seen

"""API заявок: права на сервере (закрытое = 404), идемпотентность, суммы строками, сквозной сценарий."""
import uuid

import pytest

from apps.requests.models import PaymentRequest

from .conftest import TODAY, approved_request, make_request, upload_file

pytestmark = pytest.mark.django_db
URL = "/api/v1/payment-requests"


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


def body(env, **extra):
    return {"purpose": "Кабель для объекта", "expense_category_id": str(env.cat["MATERIALS"].pk),
            "project_id": str(env.project.pk), "supplier_id": str(env.supplier.pk), "requested_amount": "12000.00",
            "items": [{"name": "Кабель UTP", "manufacturer": "Тест", "model": "Cat6-305", "quantity": "4",
                       "unit": "бухта", "price": "3000.00"}], **extra}


def test_full_flow_over_http(env, api_client_for):
    requester, ceo, cashier, accountant = (api_client_for(r) for r in ("REQUESTER", "CEO", "CASHIER", "ACCOUNTANT"))
    assert requester.post(URL, body(env), format="json").status_code == 400  # без Idempotency-Key
    headers = idem()
    created = requester.post(URL, body(env), format="json", **headers)
    assert created.status_code == 201 and created.json()["items"][0]["total"] == "12000.00"
    pk = created.json()["id"]
    assert requester.post(URL, body(env), format="json", **headers).json()["id"] == pk  # повтор не создаёт вторую
    assert PaymentRequest.unscoped.count() == 1
    assert requester.post(f"{URL}/{pk}/submit", **idem()).json()["approval_status"] == "SUBMITTED"
    assert requester.post(f"{URL}/{pk}/approve", {}, format="json", **idem()).status_code == 404
    approved = ceo.post(f"{URL}/{pk}/approve", {"approved_amount": "9000.00"}, format="json", **idem())
    assert approved.status_code == 200 and approved.json()["approved_amount"] == "9000.00"
    assert approved.json()["funding_mode"] == "FUNDED"
    payment = cashier.post(f"{URL}/{pk}/payments", {"source_money_account_id": str(env.acc.office.pk),
                                                    "amount": "9000.00"}, format="json", **idem())
    assert payment.status_code == 201, payment.content
    assert payment.json()["request"]["payment_status"] == "PAID"
    assert payment.json()["warnings"] == ["paid_without_document"]
    too_much = cashier.post(f"{URL}/{pk}/payments", {"source_money_account_id": str(env.acc.office.pk),
                                                     "amount": "0.01"}, format="json", **idem())
    assert too_much.status_code == 422 and too_much.json()["error"]["code"] == "exceeds_approved_amount"
    doc = requester.post(f"{URL}/{pk}/documents", {"doc_type": "WAYBILL", "number": "Н-1", "amount": "9000.00",
                                                   "file_ids": [str(upload_file(env.requester).pk)],
                                                   "document_date": str(TODAY), "received_on": str(TODAY)},
                         format="json", **idem())
    assert doc.status_code == 201 and doc.json()["document"]["verification_status"] == "PENDING_VERIFICATION"
    doc_id = doc.json()["document"]["id"]
    verify_url = f"{URL}/{pk}/documents/{doc_id}/verify"
    for client in (requester, cashier, accountant):  # заявка не бухгалтера — для него её нет
        assert client.post(verify_url, {"result": "VERIFIED"}, format="json", **idem()).status_code == 404
    verified = ceo.post(verify_url, {"result": "VERIFIED"}, format="json", **idem())
    assert verified.status_code == 200, verified.content
    totals = verified.json()["request"]["totals"]
    assert totals["expense_recognized"] == "9000.00" and totals["paid_without_verified_documents"] == "0.00"
    assert all(isinstance(v, str) for v in totals.values())  # суммы строками, без float
    recognitions = ceo.get(f"{URL}/{pk}/expense-recognitions").json()["results"]
    assert recognitions[0]["fact_date"] == str(TODAY) and "journal_entry_id" in recognitions[0]
    blocked = ceo.post(f"{URL}/{pk}/close", **idem())
    assert blocked.status_code == 422 and blocked.json()["error"]["details"]["blockers"] == [
        "missing_required_documents"]  # нужен ещё чек/платёжный документ
    proof = requester.post(f"{URL}/{pk}/documents", {"doc_type": "CASH_RECEIPT", "number": "Ч-1",
                                                     "amount": "9000.00", "document_date": str(TODAY),
                                                     "file_ids": [str(upload_file(env.requester).pk)],
                                                     "confirms_receipt": False}, format="json", **idem())
    ceo.post(f"{URL}/{pk}/documents/{proof.json()['document']['id']}/verify", {"result": "VERIFIED"},
             format="json", **idem())
    closed = ceo.post(f"{URL}/{pk}/close", **idem())
    assert closed.status_code == 200 and closed.json()["is_closed"] and closed.json()["close_mode"] == "CEO"
    assert set(requester.get(f"{URL}/{pk}").json()["totals"]) == {"approved", "paid", "remaining_to_pay"}


def test_foreign_and_unknown_requests_are_indistinguishable(env, api_client_for):
    req = make_request(env, env.requester)
    stranger = api_client_for("CHIEF_ENGINEER")
    for target in (req.pk, uuid.uuid4()):
        responses = [stranger.get(f"{URL}/{target}"), stranger.post(f"{URL}/{target}/submit", **idem()),
                     stranger.get(f"{URL}/{target}/payments"), stranger.get(f"{URL}/{target}/documents"),
                     stranger.post(f"{URL}/{target}/cancel", **idem())]
        assert [r.status_code for r in responses] == [404] * 5
        assert len({r.content for r in responses}) == 1  # одинаковый ответ на чужое и несуществующее
    assert stranger.get(URL).json()["results"] == []


@pytest.mark.parametrize("role", ["CHIEF_ENGINEER", "REQUESTER"])
def test_roles_without_payment_rights_get_404(env, api_client_for, role):
    req = approved_request(env, user=env.users[role], amount="1000.00")
    client = api_client_for(role)
    pay = client.post(f"{URL}/{req.pk}/payments", {"source_money_account_id": str(env.acc.office.pk),
                                                   "amount": "10.00"}, format="json", **idem())
    assert pay.status_code == 404
    assert client.get(f"{URL}/{req.pk}/close-check").status_code == 404
    assert client.post(f"{URL}/{req.pk}/close", **idem()).status_code == 404
    assert client.get(f"{URL}/{req.pk}/supplier-refunds").status_code == 404
    listing = client.get(URL).json()["results"][0]
    assert "funding_mode" not in listing and "has_over_limit" not in listing


def test_other_company_cannot_see_requests(env, other_company):
    from conftest import client_for, make_user
    req = approved_request(env, amount="1000.00")
    foreign = client_for(make_user(other_company, "CEO"))
    assert foreign.get(f"{URL}/{req.pk}").status_code == 404
    assert foreign.get(URL).json()["results"] == []

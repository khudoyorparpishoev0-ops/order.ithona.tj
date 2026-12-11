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


def _floats(value, path="$"):
    if isinstance(value, float):
        return [path]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _floats(v, f"{path}.{k}")]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _floats(v, f"{path}[{i}]")]
    return []


def test_no_floats_and_no_confidential_source_for_non_ceo(env, api_client_for):
    """Суммы во всех ответах — строки. Оплата директора из домашней кассы для остальных не имеет источника."""
    from apps.treasury.tests.conftest import fund

    from .conftest import pay

    fund(env.ceo, env.acc.home, "20000.00")
    req = approved_request(env, user=env.requester, amount="9000.00")
    pay(env, env.ceo, req, "4000.00", account=env.acc.home)
    pay(env, env.cashier, req, "1000.00")
    ceo = api_client_for("CEO")
    home_id = str(env.acc.home.pk)
    seen = {}
    for role in ("REQUESTER", "CASHIER", "CEO"):
        client = api_client_for(role)
        for url in (URL, f"{URL}/{req.pk}", f"{URL}/{req.pk}/payments", f"{URL}/{req.pk}/documents",
                    f"{URL}/{req.pk}/close-check", "/api/v1/accountable/balances", "/api/v1/accountable/issues"):
            resp = client.get(url)
            if resp.status_code != 200:
                continue
            assert _floats(resp.json()) == [], (role, url)
            seen[(role, url)] = resp.content.decode()
    for (role, url), text in seen.items():
        if role != "CEO":
            for marker in (home_id, "HOME_CASH", "CEO_ON_HAND", "PAY_HOME", "1010", "1005", "Домашняя"):
                assert marker not in text, (role, url, marker)
    assert home_id in seen[("CEO", f"{URL}/{req.pk}/payments")]
    rows = api_client_for("REQUESTER").get(f"{URL}/{req.pk}/payments").json()["results"]
    # конфиденциальная оплата либо скрыта целиком (RLS), либо показана без источника; сумма «оплачено» полная
    assert all("source_kind" not in r for r in rows if r["amount"] == "4000.00")
    assert api_client_for("REQUESTER").get(f"{URL}/{req.pk}").json()["totals"]["paid"] == "5000.00"
    # кассир не может провести оплату со счёта директора: счёт для него не существует
    cashier = api_client_for("CASHIER")
    resp = cashier.post(f"{URL}/{req.pk}/payments", {"source_money_account_id": home_id, "amount": "1.00"},
                        format="json", **idem())
    missing = cashier.post(f"{URL}/{req.pk}/payments", {"source_money_account_id": str(uuid.uuid4()),
                                                        "amount": "1.00"}, format="json", **idem())
    assert resp.status_code == missing.status_code == 404 and resp.json() == missing.json()
    assert ceo.get(f"{URL}/{req.pk}").status_code == 200


def test_print_form_and_assign(env, api_client_for):
    req = make_request(env, env.requester, "1200.00", purpose="<script>alert(1)</script> кабель")
    ceo, requester, cashier = (api_client_for(r) for r in ("CEO", "REQUESTER", "CASHIER"))
    page = requester.get(f"{URL}/{req.pk}/print")
    assert page.status_code == 200 and page["Content-Type"].startswith("text/html")
    text = page.content.decode()
    assert "<script>" not in text and "&lt;script&gt;" in text and "1200.00" in text
    assert "Расход признан" not in text  # заявителю показатели учёта не печатаются
    assert "Расход признан" in ceo.get(f"{URL}/{req.pk}/print").content.decode()
    assert cashier.get(f"{URL}/{req.pk}/print").status_code == 404  # черновик чужой заявки для кассира не существует
    body_ = {"responsible_id": str(env.accountant.pk)}
    assert requester.post(f"{URL}/{req.pk}/assign", body_, format="json", **idem()).status_code == 404
    assigned = ceo.post(f"{URL}/{req.pk}/assign", body_, format="json", **idem())
    assert assigned.status_code == 200 and assigned.json()["responsible_id"] == str(env.accountant.pk)
    missing = ceo.post(f"{URL}/{req.pk}/assign", {"responsible_id": str(uuid.uuid4())}, format="json", **idem())
    assert missing.status_code == 404

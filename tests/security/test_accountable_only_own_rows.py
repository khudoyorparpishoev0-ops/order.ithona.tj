"""AGENT-05: подотчёт — «только свой» для бухгалтера, инженера и заявителя (RBAC_MATRIX.md §3.3).

Списки /accountable/balances|issues|returns открыты всем ролям (вердикт по D-23, 13.12.2026), но чужих строк
не отдают: подотчёт бухгалтера не виден инженеру и заявителю ни в одном из трёх списков, ни по прямой ссылке.
"""
import pytest
from acceptance.flow import Flow

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(company, users, api_client_for):
    return Flow(company, users, api_client_for)


def test_staff_see_only_own_accountable_rows(flow, users):
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    issue = flow.ok("CASHIER", "POST", "/accountable/issues",
                    {"payment_request_id": rid, "from_account_id": str(flow.w["office"].pk), "amount": "300.00"})
    flow.ok("ACCOUNTANT", "POST", f"/accountable/issues/{issue['id']}/confirm-receipt")
    ret = flow.ok("ACCOUNTANT", "POST", "/accountable/returns", {"payment_request_id": rid, "amount": "50.00"})
    acc_id = str(users["ACCOUNTANT"].pk)
    # контроль: бухгалтер и CEO видят строки, иначе проверка ниже пустая
    for who in ("CEO", "ACCOUNTANT"):
        assert any(r["employee_id"] == acc_id for r in flow.ok(who, "GET", "/accountable/balances")["results"])
        assert any(r["id"] == issue["id"] for r in flow.ok(who, "GET", "/accountable/issues")["results"])
        assert any(r["id"] == ret["id"] for r in flow.ok(who, "GET", "/accountable/returns")["results"])
    for who in ("CHIEF_ENGINEER", "REQUESTER"):
        own = str(users[who].pk)
        bal = flow.ok(who, "GET", "/accountable/balances")["results"]
        assert all(r["employee_id"] == own for r in bal), (who, bal)
        for path, obj in (("issues", issue), ("returns", ret)):
            text = str(flow.ok(who, "GET", f"/accountable/{path}"))
            assert obj["id"] not in text and acc_id not in text, (who, path)
        flow.call(who, "GET", f"/accountable/employees/{acc_id}", expect=404)

"""Доступ к отчётам по коду: закрытый отчёт для роли не существует — ни просмотр, ни расшифровка, ни экспорт.

Источник — docs/RBAC_MATRIX.md §3.5: Cash Flow, P&L, баланс — только CEO; отчёт по кассе — CEO и кассир;
главный инженер и заявитель финансовых отчётов не имеют.
"""

import pytest

CLOSED = {
    "CASHIER": ("cash-flow", "pnl", "balance-sheet", "expense-recognition"),
    "ACCOUNTANT": ("cash-flow", "pnl", "balance-sheet", "cash-accounts"),
    "CHIEF_ENGINEER": ("cash-flow", "pnl", "balance-sheet", "cash-accounts", "accountable", "expense-recognition"),
    "REQUESTER": ("cash-flow", "pnl", "balance-sheet", "cash-accounts", "accountable", "expense-recognition"),
}
CASES = [(role, code) for role, codes in CLOSED.items() for code in codes]


@pytest.mark.django_db
@pytest.mark.parametrize("role,code", CASES, ids=[f"{c} as {r}" for r, c in CASES])
def test_closed_report_does_not_exist_for_role(role, code, api_client_for):
    client = api_client_for(role)
    q = "?date_from=2026-12-01&date_to=2026-12-31"
    assert client.get(f"/api/v1/reports/{code}{q}").status_code == 404
    assert client.get(f"/api/v1/reports/{code}/drilldown{q}").status_code == 404
    assert client.post(f"/api/v1/reports/{code}/exports", {"format": "XLSX"}, format="json").status_code == 404
    listed = {r["code"] for r in client.get("/api/v1/reports").json()["results"]}
    assert code not in listed

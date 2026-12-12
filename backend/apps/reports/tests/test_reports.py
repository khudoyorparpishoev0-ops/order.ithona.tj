"""Отчёты: права по пяти ролям (404), обход через экспорт (T-38), сверка итогов с главной книгой на случайных
данных, вторая компания, раскрытие строк, Excel."""
import io
import random
import uuid
from decimal import Decimal as D

import pytest
from django.db.models import Q, Sum
from openpyxl import load_workbook

from apps.accountable import services as accountable_services
from apps.audit.models import AuditEvent
from apps.core.timeutils import business_today
from apps.ledger.models import EntryLine
from apps.notifications.models import Notification
from apps.reports import policies, selectors, services
from apps.requests.tests.conftest import add_doc, approved_request, as_user, pay, verify
from apps.treasury.tests.conftest import fund, make_accounts
from conftest import STRICT_APP_ROLE, client_for

pytestmark = pytest.mark.django_db
URL = "/api/v1/reports"
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
CODES = tuple(policies.REPORTS)
ZERO = D("0.00")


def key():
    return str(uuid.uuid4())


def scenario(env, seed):
    """Случайный, но воспроизводимый набор операций: оплаты из кассы и банка, документы, выдача под отчёт."""
    rng = random.Random(seed)
    reqs = []
    for _ in range(rng.randint(3, 5)):
        amount = D(rng.randint(500, 4000))
        req = approved_request(env, amount=str(amount))
        paid = D(rng.randint(0, int(amount)))
        if paid:
            if rng.random() < 0.3:
                pay(env, env.accountant, req, str(paid), account=env.acc.bank)
            else:
                pay(env, env.cashier, req, str(paid))
        doc_amount = D(rng.randint(0, int(amount)))
        if doc_amount:
            doc = add_doc(env, env.accountant, req, str(doc_amount))
            if rng.random() < 0.7:
                verify(env, env.ceo, req, doc)
        reqs.append(req)
    req = approved_request(env, amount="3000.00")
    with as_user(env.cashier):
        issue = accountable_services.issue(req.pk, from_account_id=env.acc.office.pk,
                                           amount=D(rng.randint(100, 2000)), idempotency_key=key(), purpose="Закупка")
    if rng.random() < 0.6:
        with as_user(env.accountant):
            accountable_services.confirm_issue(issue.pk, key())
    return reqs


def book(company, code, currency=None):
    """Независимый путь проверки: сальдо счёта прямо по строкам проводок (дебет − кредит)."""
    qs = EntryLine.unscoped.filter(company=company, account_code=code)
    field = "amount_base"
    if currency:
        qs, field = qs.filter(currency=currency), "amount"
    agg = qs.aggregate(d=Sum(field, filter=Q(side="DEBIT")), c=Sum(field, filter=Q(side="CREDIT")))
    return (agg["d"] or ZERO) - (agg["c"] or ZERO)


def build(user, code, **params):
    with as_user(user):
        return services.build(code, params)


def row(data, row_key):
    return next(r for r in data["rows"] if r["key"] == row_key)


# ------------------------------------------------------------------ права

EXPECTED = {
    "cash-flow": {"CEO"}, "pnl": {"CEO"}, "balance-sheet": {"CEO"}, "cash-accounts": {"CEO", "CASHIER"},
    "accountable": {"CEO", "CASHIER", "ACCOUNTANT"}, "expense-recognition": {"CEO"},
}


@pytest.mark.parametrize("role", ROLES)
def test_each_report_by_role_closed_is_404_like_unknown(env, role):
    client = client_for(env.users[role])
    unknown = client.get(f"{URL}/no-such-report")
    assert unknown.status_code == 404
    for code in CODES:
        allowed = role in EXPECTED[code]
        for path in (f"{URL}/{code}", f"{URL}/{code}/drilldown?line=x"):
            resp = client.get(path)
            if not allowed:
                assert resp.status_code == 404 and resp.json() == unknown.json(), (role, path)
        assert client.get(f"{URL}/{code}").status_code == (200 if allowed else 404), (role, code)
    listed = {r["code"] for r in client.get(URL).json()["results"]}
    assert listed == {c for c in CODES if role in EXPECTED[c]}


@pytest.mark.parametrize("role", ROLES)
def test_export_cannot_bypass_report_permissions(env, role):
    """T-38: экспорт закрытого отчёта — тот же 404; ничего не формируется и в аудит как экспорт не пишется."""
    client = client_for(env.users[role])
    unknown = client.post(f"{URL}/no-such-report/exports", {"format": "XLSX"}, format="json")
    for code in CODES:
        resp = client.post(f"{URL}/{code}/exports", {"format": "XLSX"}, format="json")
        if role in EXPECTED[code]:
            assert resp.status_code == 200, (role, code, resp.content[:200])
            assert resp["Content-Type"].startswith("application/vnd.openxmlformats")
        else:
            assert resp.status_code == 404 and resp.json() == unknown.json(), (role, code)
    exported = set(AuditEvent.objects.filter(action="reports.exported", actor_id=env.users[role].pk)
                   .values_list("object_id", flat=True))
    assert exported == {c for c in CODES if role in EXPECTED[c]}


def test_anonymous_and_half_session_get_nothing(env):
    from rest_framework.test import APIClient

    assert APIClient().get(f"{URL}/cash-flow").status_code in (401, 403)
    assert client_for(env.ceo, mfa_ok=False).get(f"{URL}/cash-flow").status_code in (401, 403)


def test_confidential_export_needs_fresh_second_factor_and_is_audited(env):
    stale = client_for(env.ceo, fresh_mfa=False)
    resp = stale.post(f"{URL}/balance-sheet/exports", {"format": "XLSX"}, format="json")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "mfa_step_up_required"
    assert not AuditEvent.objects.filter(action="reports.exported").exists()
    # Неконфиденциальный отчёт свежего кода не требует.
    assert stale.post(f"{URL}/accountable/exports", {"format": "XLSX"}, format="json").status_code == 200
    resp = client_for(env.ceo).post(f"{URL}/balance-sheet/exports", {"format": "XLSX"}, format="json")
    assert resp.status_code == 200
    ev = AuditEvent.objects.get(action="reports.exported", object_id="balance-sheet")
    assert ev.actor_id == env.ceo.pk and ev.data["format"] == "XLSX" and len(ev.data["sha256"]) == 64
    assert AuditEvent.objects.filter(action="reports.viewed").count() == 0
    client_for(env.ceo).get(f"{URL}/pnl")
    assert AuditEvent.objects.filter(action="reports.viewed", object_id="pnl").count() == 1


def test_export_by_staff_notifies_ceo_without_figures(env):
    scenario(env, 1)
    client = client_for(env.cashier)
    assert client.post(f"{URL}/cash-accounts/exports", {"format": "XLSX"}, format="json").status_code == 200
    def exported():  # уведомление читает сам получатель: чужое приложение прочитать не может (RLS)
        with as_user(env.ceo):
            return list(Notification.unscoped.filter(kind="REPORT_EXPORTED"))

    (n,) = exported()
    assert n.recipient_id == env.ceo.pk and n.params == {"actor_role": "CASHIER", "report": "cash-accounts"}
    # кассир не видит уведомление директора ни через API (во всех режимах), ни в БД (строгий режим: RLS)
    items = client.get("/api/v1/notifications").json()
    items = items.get("results", items.get("items", items)) if isinstance(items, dict) else items
    assert not [i for i in items if i.get("kind") == "REPORT_EXPORTED"]
    if STRICT_APP_ROLE:
        with as_user(env.cashier):
            assert not Notification.unscoped.filter(kind="REPORT_EXPORTED").exists()
    client_for(env.ceo).post(f"{URL}/cash-accounts/exports", {"format": "XLSX"}, format="json")
    assert len(exported()) == 1


def test_unsupported_format_and_bad_params(env):
    client = client_for(env.ceo)
    resp = client.post(f"{URL}/pnl/exports", {"format": "CSV"}, format="json")
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "format_not_supported"
    assert client.get(f"{URL}/pnl?date_from=2027-13-01").status_code == 400
    assert client.get(f"{URL}/pnl?date_from=2027-02-01&date_to=2027-01-01").status_code == 400
    assert client.get(f"{URL}/cash-flow?currency=<script>").status_code == 400


# ------------------------------------------------------------------ сверка с книгой на случайных данных

@pytest.mark.parametrize("seed", range(6))
def test_reports_reconcile_with_ledger_on_random_data(env, seed):
    scenario(env, seed)
    company = env.company
    today = business_today()

    cf = build(env.ceo, "cash-flow")
    assert cf["control"]["reconciled"], cf["control"]
    closing = row(cf, "CLOSING_BALANCE")["cells"]
    for kind, code in selectors.KIND_CODE.items():
        assert closing[kind.lower()] == book(company, code)
    assert closing["total"] == sum((book(company, c) for c in selectors.KIND_CODE.values()), ZERO)
    flows = sum((r["cells"]["total"] for r in cf["rows"] if r["kind"] == "LINE"), ZERO)
    assert row(cf, "OPENING_BALANCE")["cells"]["total"] + flows == closing["total"]
    assert row(cf, "MEMO_1040")["cells"]["total"] == book(company, "1040")
    assert row(cf, "MEMO_1100")["cells"]["total"] == book(company, "1100")
    # Денежный поток по оплатам равен сумме строк раскрытия.
    with as_user(env.ceo):
        ops = services.drilldown("cash-flow", {}, "SUPPLIER_PAYMENTS")["operations"]
    signed = sum((o["amount_base"] if o["side"] == "DEBIT" else -o["amount_base"] for o in ops), ZERO)
    assert signed == row(cf, "SUPPLIER_PAYMENTS")["cells"]["total"]

    cf_tjs = build(env.ceo, "cash-flow", currency="TJS")
    assert cf_tjs["control"]["reconciled"]
    assert row(cf_tjs, "CLOSING_BALANCE")["cells"]["office_cash"] == book(company, "1020", "TJS")

    pnl = build(env.ceo, "pnl")
    assert pnl["control"]["reconciled"], pnl["control"]
    expenses = sum((book(company, c) for c in selectors.EXPENSE_CODES), ZERO)
    income = -sum((book(company, c) for c in selectors.INCOME_CODES), ZERO)
    assert row(pnl, "NET")["cells"]["amount"] == income - expenses
    cogs = sum((r["cells"]["amount"] for r in pnl["rows"] if r["key"].startswith("5010_")), ZERO)
    assert cogs == book(company, "5010")
    assert row(pnl, "MEMO_1210")["cells"]["amount"] == book(company, "1210")
    assert row(pnl, "MEMO_2010")["cells"]["amount"] == -book(company, "2010")

    bs = build(env.ceo, "balance-sheet")
    assert bs["control"]["reconciled"], bs["control"]
    assets = row(bs, "ASSETS_TOTAL")["cells"]["end"]
    assert assets == row(bs, "LIABILITIES_TOTAL")["cells"]["end"] + row(bs, "EQUITY_TOTAL")["cells"]["end"]
    asset_codes = [r["key"] for r in bs["rows"] if r["key"][:1] == "1" and r["kind"] == "LINE"]
    assert assets == sum((book(company, c) for c in asset_codes), ZERO)
    assert row(bs, "CURRENT_RESULT")["cells"]["end"] == income - expenses

    ca = build(env.ceo, "cash-accounts")
    assert ca["control"]["reconciled"] and ca["control"]["checks"], ca["control"]
    assert row(ca, str(env.acc.office.pk))["cells"]["closing"] == book(company, "1020", "TJS")

    er = build(env.ceo, "expense-recognition")
    assert er["control"]["reconciled"], er["control"]
    total = row(er, "TOTAL_TJS")["cells"]
    assert total["paid_without_verified_documents"] == book(company, "1210")
    assert total["recognized_unpaid"] == -book(company, "2010")
    assert total["expense_recognized"] == expenses
    assert total["expense_recognized"] == (total["paid"] - total["paid_without_verified_documents"]
                                           + total["recognized_unpaid"])

    acc = build(env.ceo, "accountable")
    assert acc["control"]["reconciled"], acc["control"]
    held = sum((r["cells"]["balance"] for r in acc["rows"] if r["kind"] == "TOTAL"), ZERO)
    assert held == book(company, "1100")

    # Период до начала операций пуст, период «с завтра» ничего не теряет в остатках на начало.
    past = build(env.ceo, "cash-flow", date_from="2020-01-01", date_to="2020-01-31")
    assert row(past, "CLOSING_BALANCE")["cells"]["total"] == ZERO and past["control"]["reconciled"]
    assert today >= cf["params"]["date_from"]


# ------------------------------------------------------------------ ограниченные представления

def test_cashier_sees_only_own_cash_and_nothing_confidential(env):
    scenario(env, 3)
    with as_user(env.ceo):
        fund(env.ceo, env.acc.home, "70000.00")
    full = build(env.ceo, "cash-accounts")
    assert {str(env.acc.home.pk), str(env.acc.onhand.pk), str(env.acc.office.pk)} <= {r["key"] for r in full["rows"]}
    data = build(env.cashier, "cash-accounts")
    keys = {r["key"] for r in data["rows"] if r["kind"] == "LINE"}
    assert keys == {str(env.acc.office.pk), str(env.acc.office_usd.pk)}
    text = repr(data)
    for hidden in (str(env.acc.home.pk), str(env.acc.onhand.pk), "Домашняя", "директор", "70000"):
        assert hidden not in text
    assert data["control"]["reconciled"]
    client = client_for(env.cashier)
    own = client.get(f"{URL}/cash-accounts/drilldown?line={env.acc.office.pk}")
    assert own.status_code == 200 and own.json()["operations"]
    assert all("entry_id" not in o for o in own.json()["operations"])
    missing = client.get(f"{URL}/cash-accounts/drilldown?line={uuid.uuid4()}")
    foreign = client.get(f"{URL}/cash-accounts/drilldown?line={env.acc.home.pk}")
    assert foreign.status_code == 404 and foreign.json() == missing.json()
    # Экспорт кассира содержит ровно то же, что экран.
    resp = client.post(f"{URL}/cash-accounts/exports", {"format": "XLSX"}, format="json")
    wb = load_workbook(io.BytesIO(resp.content))
    cells = " ".join(str(c.value) for ws in wb for r in ws.iter_rows() for c in r if c.value is not None)
    assert "Офисная касса" in cells and "Домашняя" not in cells and "70000" not in cells and "1005" not in cells


def test_accountant_sees_own_requests_and_own_accountable(env):
    scenario(env, 2)
    foreign = approved_request(env, user=env.requester, amount="777.00")
    pay(env, env.cashier, foreign, "777.00")
    # «Расходы: признано и оплачено» бухгалтеру закрыт (RBAC_MATRIX, строгий вариант до решения директора):
    # экран, раскрытие, Excel, PDF — 404 как у неизвестного отчёта; в каталоге отчёта нет.
    assert str(foreign.pk) in {r["key"] for r in build(env.ceo, "expense-recognition")["rows"]}
    client = client_for(env.accountant)
    unknown = client.get(f"{URL}/no-such-report")
    resp = client.get(f"{URL}/expense-recognition")
    assert resp.status_code == 404 and resp.json() == unknown.json()
    assert client.get(f"{URL}/expense-recognition/drilldown?line={foreign.pk}").status_code == 404
    for fmt in ("XLSX", "PDF"):
        resp = client.post(f"{URL}/expense-recognition/exports", {"format": fmt}, format="json")
        assert resp.status_code == 404 and b"%PDF" not in resp.content and not resp.content.startswith(b"PK")
    assert "expense-recognition" not in {r["code"] for r in client.get(URL).json()["results"]}
    assert not AuditEvent.objects.filter(action__in=("reports.exported", "reports.viewed"),
                                         object_id="expense-recognition", actor_id=env.accountant.pk).exists()

    acc = build(env.accountant, "accountable")
    assert {r["key"].split(":")[0] for r in acc["rows"] if r["kind"] == "LINE"} <= {str(env.accountant.pk)}
    cashier_view = build(env.cashier, "accountable")
    assert [c["key"] for c in cashier_view["columns"]] == ["currency", "issued", "returned"]
    assert all(set(r["cells"]) == {"currency", "issued", "returned"} for r in cashier_view["rows"])


def test_second_company_is_isolated(env, other_company, other_ceo):
    scenario(env, 4)
    with as_user(other_ceo):
        data = {code: services.build(code, {}) for code in CODES}
    assert row(data["cash-flow"], "CLOSING_BALANCE")["cells"]["total"] == ZERO
    assert row(data["pnl"], "NET")["cells"]["amount"] == ZERO
    assert row(data["balance-sheet"], "ASSETS_TOTAL")["cells"]["end"] == ZERO
    for code in ("cash-accounts", "accountable", "expense-recognition"):
        assert [r for r in data[code]["rows"] if r["kind"] == "LINE"] == [], code
    client = client_for(other_ceo)
    assert client.get(f"{URL}/cash-accounts/drilldown?line={env.acc.office.pk}").status_code == 404
    # Свои данные второй компании не смешиваются с первой.
    from conftest import make_user

    users2 = {"CEO": other_ceo, "CASHIER": make_user(other_company, "CASHIER"),
              "ACCOUNTANT": make_user(other_company, "ACCOUNTANT")}
    acc2 = make_accounts(other_company, users2)
    fund(other_ceo, acc2.office, "123.00")
    with as_user(other_ceo):
        assert row(services.build("cash-flow", {}), "CLOSING_BALANCE")["cells"]["total"] == D("123.00")
    assert row(build(env.ceo, "cash-flow"), "CLOSING_BALANCE")["cells"]["total"] == sum(
        (book(env.company, c) for c in selectors.KIND_CODE.values()), ZERO)


# ------------------------------------------------------------------ Excel и формат вывода

def test_xlsx_numbers_are_decimal_and_text_is_escaped(env):
    scenario(env, 5)
    data = build(env.ceo, "cash-accounts")
    data["rows"][0]["label"] = "=HYPERLINK(\"http://evil\")"
    content = services.render_xlsx(data, company_name="+ООО", user_name="@user")
    wb = load_workbook(io.BytesIO(content))
    assert wb.sheetnames == ["Отчёт", "Параметры"] and all(ws.sheet_state == "visible" for ws in wb)
    ws = wb["Отчёт"]
    values = [c.value for r in ws.iter_rows() for c in r if c.value is not None]
    assert "'=HYPERLINK(\"http://evil\")" in values and "'+ООО" in values and "'@user" in values
    assert not any(isinstance(v, str) and v.startswith(("=", "+", "@")) for v in values)
    closing = data["rows"][0]["cells"]["closing"]
    numeric = [c for r in ws.iter_rows() for c in r if c.number_format == "#,##0.00"]
    assert numeric and all(c.data_type == "n" for c in numeric)
    assert any(D(str(c.value)).quantize(D("0.01")) == closing for c in numeric)


def test_api_money_is_string_and_no_float(env):
    scenario(env, 0)
    body = client_for(env.ceo).get(f"{URL}/cash-flow").json()

    def walk(value):
        assert not isinstance(value, float), value
        for item in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()):
            walk(item)

    walk(body)
    cell = next(r for r in body["rows"] if r["key"] == "CLOSING_BALANCE")["cells"]["total"]
    assert isinstance(cell, str) and D(cell) == D(cell).quantize(D("0.01"))


def test_unreconciled_report_is_marked_and_not_exported(env, monkeypatch):
    scenario(env, 1)
    real = selectors.ledger.account_balance

    def skewed(company_id, code, **kw):
        bal = real(company_id, code, **kw)
        if code == "1020":
            return type(bal)(bal.amount_by_currency, bal.amount_base + D("0.01"))
        return bal

    monkeypatch.setattr(selectors.ledger, "account_balance", skewed)
    client = client_for(env.ceo)
    body = client.get(f"{URL}/cash-flow").json()
    assert body["control"]["reconciled"] is False
    resp = client.post(f"{URL}/cash-flow/exports", {"format": "XLSX"}, format="json")
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "report_not_reconciled"


# ------------------------------------------------------------------ PDF

@pytest.mark.parametrize("role", ROLES)
def test_pdf_export_follows_same_permissions(env, role):
    """PDF идёт тем же путём, что Excel: закрытый отчёт — 404 как неизвестный, файл не формируется."""
    client = client_for(env.users[role])
    unknown = client.post(f"{URL}/no-such-report/exports", {"format": "PDF"}, format="json")
    for code in CODES:
        resp = client.post(f"{URL}/{code}/exports", {"format": "PDF"}, format="json")
        if role in EXPECTED[code]:
            assert resp.status_code == 200, (role, code, resp.content[:200])
            assert resp["Content-Type"] == "application/pdf" and resp.content.startswith(b"%PDF-")
            assert resp["Content-Disposition"].endswith('.pdf"') and resp["Cache-Control"] == "no-store"
        else:
            assert resp.status_code == 404 and resp.json() == unknown.json(), (role, code)
            assert b"%PDF" not in resp.content
    exported = AuditEvent.objects.filter(action="reports.exported", actor_id=env.users[role].pk)
    assert {e.object_id for e in exported} == {c for c in CODES if role in EXPECTED[c]}
    assert all(e.data["format"] == "PDF" and len(e.data["sha256"]) == 64 for e in exported)


def test_pdf_confidential_needs_fresh_second_factor(env):
    stale = client_for(env.ceo, fresh_mfa=False)
    resp = stale.post(f"{URL}/pnl/exports", {"format": "PDF"}, format="json")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "mfa_step_up_required"
    assert not AuditEvent.objects.filter(action="reports.exported").exists()


def test_pdf_is_built_from_screen_data_and_escapes_text(env):
    scenario(env, 5)
    data = build(env.ceo, "cash-accounts")
    closing = data["rows"][0]["cells"]["closing"]
    data["rows"][0]["label"] = "<script>alert(1)</script><img src=\"file:///etc/passwd\">"
    page = services.render_html(data, company_name="<b>ООО</b>", user_name="a&b")
    assert "<script>alert" not in page and "<img" not in page and "<b>ООО" not in page
    assert "&lt;script&gt;" in page and "&lt;b&gt;ООО" in page and "a&amp;b" in page
    assert f"{closing:,.2f}".replace(",", "\u00a0") in page
    assert services.render_pdf(data, company_name="ООО", user_name="u").startswith(b"%PDF-")


def test_unreconciled_report_is_not_exported_as_pdf(env, monkeypatch):
    original = selectors.BUILDERS["cash-flow"]

    def broken(params):
        data = original(params)
        data["control"]["reconciled"] = False
        return data

    monkeypatch.setitem(selectors.BUILDERS, "cash-flow", broken)
    resp = client_for(env.ceo).post(f"{URL}/cash-flow/exports", {"format": "PDF"}, format="json")
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "report_not_reconciled"
    assert not AuditEvent.objects.filter(action="reports.exported").exists()


def test_pnl_and_balance_rows_drill_down_to_ledger_lines(env):
    """Раскрытие строк P&L и баланса: операции — строки главной книги, их сумма равна сумме строки отчёта."""
    scenario(env, 3)
    data = build(env.ceo, "pnl")
    lines = [r for r in data["rows"] if r["drill"]]
    assert lines and all(r["kind"] == "LINE" for r in lines)
    assert not any(r["drill"] for r in data["rows"] if r["kind"] in ("TOTAL", "SECTION", "MEMO"))
    checked = 0
    with as_user(env.ceo):
        for r in lines:
            ops = services.drilldown("pnl", {}, r["key"])["operations"]
            signed = sum((o["amount_base"] if o["side"] == "DEBIT" else -o["amount_base"] for o in ops), D("0"))
            if r["key"].startswith(("5", "6")):  # расходные строки: дебет минус кредит
                assert signed == r["cells"]["amount"], r["key"]
                checked += bool(ops)
            assert all(o["entry_id"] and o["number"] for o in ops)
    assert checked
    sheet = build(env.ceo, "balance-sheet")
    row_of = next(r for r in sheet["rows"] if r["key"] == "1020")
    assert row_of["drill"]
    with as_user(env.ceo):
        ops = services.drilldown("balance-sheet", {}, "1020")["operations"]
    signed = (o["amount_base"] if o["side"] == "DEBIT" else -o["amount_base"] for o in ops)
    assert sum(signed, D("0")) == row_of["cells"]["change"]
    client = client_for(env.ceo)
    for code, line in (("pnl", "NET"), ("pnl", "MEMO_1210"), ("pnl", "5010_NOPE"), ("balance-sheet", "ASSETS_TOTAL"),
                       ("balance-sheet", "9999")):
        assert client.get(f"{URL}/{code}/drilldown?line={line}").status_code == 404, (code, line)
    for role in ("CASHIER", "ACCOUNTANT", "REQUESTER"):
        other = client_for(env.users[role])
        assert other.get(f"{URL}/pnl/drilldown?line=6010").status_code == 404
        assert other.get(f"{URL}/balance-sheet/drilldown?line=1020").status_code == 404

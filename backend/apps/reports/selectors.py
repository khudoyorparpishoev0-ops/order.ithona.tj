"""Построители отчётов. Только детерминированный код и Decimal; данные чужих модулей — через их selectors.

Каждый отчёт — словарь единой формы:
    {"code", "title", "confidential", "params", "columns": [{"key", "title", "type"}],
     "rows": [{"key", "label", "kind", "cells": {...}, "drill": bool}],
     "control": {"reconciled": bool, "checks": [{"name", "report", "ledger", "ok"}]}, "notes": [...]}
Экран и экспорт строятся из одного и того же словаря, поэтому экспорт не может вернуть больше экрана.
Вид строки (`kind`): SECTION, LINE, TOTAL, MEMO. Строка с `drill` раскрывается до операций (`drilldown`).
"""
import datetime as dt
import uuid
from collections import defaultdict
from decimal import Decimal

from apps.accountable import selectors as accountable
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.timeutils import business_today
from apps.ledger import selectors as ledger
from apps.requests import selectors as requests_sel
from apps.treasury import selectors as treasury

from .policies import REPORTS

ZERO = Decimal("0.00")
BASE = "TJS"
CASH_KINDS = ("CEO_ON_HAND", "HOME_CASH", "OFFICE_CASH")
MONEY_KINDS = (*CASH_KINDS, "BANK")
KIND_CODE = {"CEO_ON_HAND": "1005", "HOME_CASH": "1010", "OFFICE_CASH": "1020", "BANK": "1030"}
KIND_TITLE = {"CEO_ON_HAND": "Деньги у генерального директора (1005)", "HOME_CASH": "Домашняя касса (1010)",
              "OFFICE_CASH": "Офисная касса (1020)", "BANK": "Банковские счета (1030)"}

# Cash Flow: классификация по типу операции проводки (REPORTS_SPEC §2.1), а не по корреспондирующему счёту.
CF_LINES = (
    ("CUSTOMERS", "Поступления от заказчиков", ("CUST_ADVANCE", "CUST_PAYMENT")),
    ("CUSTOMER_REFUNDS", "Возвраты заказчикам", ("CUST_REFUND_ADV",)),
    ("SUPPLIER_PAYMENTS", "Оплаты по заявкам (поставщикам)", ("PAY_CASHIER", "PAY_BANK", "PAY_HOME")),
    ("SUPPLIER_REFUNDS", "Возвраты от поставщиков", ("SUP_REFUND_CASH",)),
    ("OTHER_INCOME", "Прочие поступления", ("OTHER_INCOME",)),
)
CF_NON_FLOW = (
    ("TRANSFERS", "Передачи: деньги в пути и выдача под отчёт (нетто)",
     ("TRANSFER_SEND", "TRANSFER_RECEIVE", "TRANSFER_INSTANT")),
    ("FX", "Обмен валют, комиссии и курсовые разницы", ()),
    ("OPENING", "Ввод и сверка начальных остатков", ("OPENING_PROVISIONAL", "HISTORY_RECONCILIATION")),
    ("CORRECTIONS", "Корректировки и сторно", ("CORRECTION", "REVERSAL")),
    ("OTHER", "Прочие операции", ()),
)
CF_BY_OP = {op: key for key, _t, ops in (*CF_LINES, *CF_NON_FLOW) for op in ops}

INCOME_CODES = ("4010", "4020", "4030", "4031")
EXPENSE_CODES = ("5010", "5020", "6010", "6020", "6030", "6040", "6050", "6051", "6090")
BUDGET_ITEMS = (
    ("LABOR", "оплата труда"), ("EQUIPMENT", "оборудование"), ("MATERIALS", "материалы"),
    ("INSTALLATION", "монтаж"), ("SUBCONTRACTORS", "субподрядчики"), ("TRANSPORT", "транспорт"),
    ("MEALS", "питание"), ("TRAVEL", "командировки"), ("EQUIPMENT_RENTAL", "аренда оборудования"),
    ("OTHER", "прочее"),
)


def _classify(operation_type: str) -> str:
    if operation_type in CF_BY_OP:
        return CF_BY_OP[operation_type]
    return "FX" if operation_type.startswith("FX_") else "OTHER"


def _signed(line, base: bool) -> Decimal:
    value = line.amount_base if base else line.amount
    return value if line.side == "DEBIT" else -value


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _row(key, label, kind="LINE", cells=None, drill=False) -> dict:
    return {"key": key, "label": label, "kind": kind, "cells": cells or {}, "drill": drill}


def _col(key, title, type_="money") -> dict:
    return {"key": key, "title": title, "type": type_}


def _check(name, report, book) -> dict:
    return {"name": name, "report": report, "ledger": book, "ok": report == book}


def _result(code, params, columns, rows, checks, notes=()) -> dict:
    report = REPORTS[code]
    shown = {k: v for k, v in params.items() if v is not None and (report.uses_period or not k.startswith("date_"))}
    return {"code": code, "title": report.title, "confidential": report.confidential, "params": shown,
            "columns": columns, "rows": rows,
            "control": {"reconciled": all(c["ok"] for c in checks), "checks": checks}, "notes": list(notes)}


def _money_accounts(kinds, currency=None):
    accounts = treasury.visible_accounts(current_company_id(), current_user_id())
    return [a for a in accounts if a.kind in kinds and (currency is None or a.currency == currency)]


def _lines(account, date_to):
    return treasury.account_operations(current_company_id(), current_user_id(), account.pk).filter(
        entry_date__lte=date_to)


def _operation(line, account=None) -> dict:
    data = {"date": line.entry_date, "number": line.entry.number, "operation_type": line.entry.operation_type,
            "side": line.side, "amount": line.amount, "currency": line.currency, "amount_base": line.amount_base,
            "description": line.entry.description, "status": line.entry.status,
            "payment_request_id": line.payment_request_id and str(line.payment_request_id)}
    if account is not None:
        data["account"] = account.name
    if current_role() == "CEO":
        data["entry_id"] = str(line.entry_id)
    return data


# ---------------------------------------------------------------- Cash Flow (только CEO)

def _cash_flow_scan(params):
    base = params["currency"] is None
    opening = defaultdict(lambda: ZERO)
    flows = defaultdict(lambda: defaultdict(lambda: ZERO))
    operations = defaultdict(list)
    for account in _money_accounts(MONEY_KINDS, params["currency"]):
        for line in _lines(account, params["date_to"]):
            value = _signed(line, base)
            if line.entry_date < params["date_from"]:
                opening[account.kind] += value
            else:
                key = _classify(line.entry.operation_type)
                flows[key][account.kind] += value
                operations[key].append((line, account))
    return opening, flows, operations


def cash_flow(params) -> dict:
    cid, base = current_company_id(), params["currency"] is None
    opening, flows, _ops = _cash_flow_scan(params)

    def cells(by_kind):
        out = {k.lower(): by_kind.get(k, ZERO) for k in MONEY_KINDS}
        out["total"] = sum(out.values(), ZERO)
        return out

    def total_of(keys):
        acc = defaultdict(lambda: ZERO)
        for key in keys:
            for kind, value in flows.get(key, {}).items():
                acc[kind] += value
        return acc

    rows = [_row("OPENING_BALANCE", "Остаток на начало периода", "TOTAL", cells(opening)),
            _row("OPERATING", "Операционная деятельность", "SECTION")]
    rows += [_row(k, t, "LINE", cells(flows.get(k, {})), drill=True) for k, t, _o in CF_LINES]
    rows.append(_row("OPERATING_TOTAL", "Итого по операционной деятельности", "TOTAL",
                     cells(total_of(k for k, _t, _o in CF_LINES))))
    rows.append(_row("NON_FLOW", "Не является денежным потоком (справочно)", "SECTION"))
    rows += [_row(k, t, "LINE", cells(flows.get(k, {})), drill=True) for k, t, _o in CF_NON_FLOW]
    closing = defaultdict(lambda: ZERO, opening)
    for kind, value in total_of(flows.keys()).items():
        closing[kind] += value
    rows.append(_row("CLOSING_BALANCE", "Остаток на конец периода", "TOTAL", cells(closing)))

    def book(code, on_date):
        bal = ledger.account_balance(cid, code, on_date=on_date)
        return bal.amount_base if base else bal.amount_by_currency.get(params["currency"], ZERO)

    for code, title in (("1040", "Деньги в пути на конец периода (1040)"),
                        ("1100", "Подотчётные средства на конец периода (1100)")):
        rows.append(_row(f"MEMO_{code}", title, "MEMO", {"total": book(code, params["date_to"])}))
    checks = [_check(f"Остаток на конец = сальдо {KIND_CODE[k]}", closing[k], book(KIND_CODE[k], params["date_to"]))
              for k in MONEY_KINDS]
    columns = [_col(k.lower(), KIND_TITLE[k]) for k in MONEY_KINDS] + [_col("total", "Итого")]
    notes = ["BASE_CURRENCY" if base else "OPERATION_CURRENCY"]
    return _result("cash-flow", params, columns, rows, checks, notes)


def cash_flow_drill(params, line_key) -> list[dict] | None:
    known = {k for k, _t, _o in (*CF_LINES, *CF_NON_FLOW)}
    if line_key not in known:
        return None
    _opening, _flows, operations = _cash_flow_scan(params)
    return [_operation(line, account) for line, account in operations.get(line_key, [])]


# ---------------------------------------------------------------- Отчёт по кассам (CEO — все, кассир — своя)

def cash_accounts(params) -> dict:
    cid, is_ceo = current_company_id(), current_role() == "CEO"
    rows, checks = [], []
    totals = defaultdict(lambda: defaultdict(lambda: ZERO))
    by_code = defaultdict(lambda: ZERO)
    for account in _money_accounts(CASH_KINDS, params["currency"]):
        cells = {"currency": account.currency, "opening": ZERO, "inflow": ZERO, "outflow": ZERO}
        for line in _lines(account, params["date_to"]):
            value = _signed(line, base=False)
            if line.entry_date < params["date_from"]:
                cells["opening"] += value
            elif value >= 0:
                cells["inflow"] += value
            else:
                cells["outflow"] -= value
        cells["closing"] = cells["opening"] + cells["inflow"] - cells["outflow"]
        rows.append(_row(str(account.pk), account.name, "LINE", cells, drill=True))
        for key in ("opening", "inflow", "outflow", "closing"):
            totals[account.currency][key] += cells[key]
        by_code[(account.ledger_code, account.currency)] += cells["closing"]
        balance_row = getattr(account, "balance_row", None)
        if params["date_to"] >= business_today() and balance_row is not None:
            checks.append(_check(f"{account.name}: остаток на конец = текущий остаток счёта",
                                 cells["closing"], balance_row.balance))
    for currency in sorted(totals):
        rows.append(_row(f"TOTAL_{currency}", f"Итого, {currency}", "TOTAL",
                         {"currency": currency, **totals[currency]}))
    if is_ceo:  # сверка с главной книгой — только директору: сальдо счёта книги покрывает все кассы вида
        for (code, currency), closing in sorted(by_code.items()):
            book = ledger.account_balance(cid, code, on_date=params["date_to"]).amount_by_currency.get(currency, ZERO)
            checks.append(_check(f"Сальдо {code}, {currency}", closing, book))
    columns = [_col("currency", "Валюта", "text"), _col("opening", "Остаток на начало"), _col("inflow", "Получено"),
               _col("outflow", "Выдано и оплачено"), _col("closing", "Остаток на конец")]
    return _result("cash-accounts", params, columns, rows, checks, ["OPERATION_CURRENCY"])


def cash_accounts_drill(params, line_key) -> list[dict] | None:
    account = next((a for a in _money_accounts(CASH_KINDS) if str(a.pk) == line_key), None)
    if account is None:
        return None
    return [_operation(line) for line in _lines(account, params["date_to"]).filter(
        entry_date__gte=params["date_from"])]


# ---------------------------------------------------------------- Подотчётные средства

def _names(issues) -> dict:
    return {str(i.employee_id): i.employee.full_name or "" for i in issues.select_related("employee")}


def accountable_funds(params) -> dict:
    role, uid = current_role(), current_user_id()
    rows, checks = [], []
    issues = accountable.visible_issues()
    names = _names(issues)
    if role == "CASHIER":  # выданное им и возвращённое ему, без детализации расходов (REPORTS_SPEC §2.8)
        acc = defaultdict(lambda: {"issued": ZERO, "returned": ZERO})
        for issue in issues.filter(issued_by_id=uid).exclude(status="CANCELLED"):
            acc[(str(issue.employee_id), issue.currency)]["issued"] += issue.amount
        returns = accountable.visible_returns().filter(receiver_id=uid).exclude(status="CANCELLED")
        for ret in returns.select_related("employee"):
            names.setdefault(str(ret.employee_id), ret.employee.full_name or "")
            acc[(str(ret.employee_id), ret.currency)]["returned"] += ret.amount
        for (employee_id, currency), cells in sorted(acc.items(), key=lambda kv: (names.get(kv[0][0], ""), kv[0])):
            rows.append(_row(f"{employee_id}:{currency}", names.get(employee_id, ""), "LINE",
                             {"currency": currency, **cells}, drill=True))
        columns = [_col("currency", "Валюта", "text"), _col("issued", "Выдано мной"),
                   _col("returned", "Возвращено мне")]
        return _result("accountable", params, columns, rows, checks)

    totals = defaultdict(lambda: defaultdict(lambda: ZERO))
    keys = ("received", "paid", "supplier_refunds", "returned", "balance", "must_return_to_cash", "overdue")
    for item in accountable.balances():
        for card in item["currencies"]:
            cells = {"currency": card["currency"], **{k: card[k] for k in keys}}
            rows.append(_row(f"{item['employee_id']}:{card['currency']}", names.get(item["employee_id"], ""),
                             "LINE", cells, drill=True))
            for k in keys:
                totals[card["currency"]][k] += card[k]
    rows.sort(key=lambda r: (r["label"], r["key"]))
    for currency in sorted(totals):
        rows.append(_row(f"TOTAL_{currency}", f"Итого, {currency}", "TOTAL",
                         {"currency": currency, **totals[currency]}))
        if role == "CEO":
            book = ledger.account_balance(current_company_id(), "1100").amount_by_currency.get(currency, ZERO)
            checks.append(_check(f"Остаток подотчёта = сальдо 1100, {currency}", totals[currency]["balance"], book))
    columns = [_col("currency", "Валюта", "text"), _col("received", "Получено"), _col("paid", "Оплачено"),
               _col("supplier_refunds", "Возвращено поставщиком"), _col("returned", "Сдано в кассу"),
               _col("balance", "Остаток на руках"), _col("must_return_to_cash", "К сдаче кассиру"),
               _col("overdue", "Просрочено")]
    return _result("accountable", params, columns, rows, checks)


def accountable_drill(params, line_key) -> list[dict] | None:
    employee_id, _sep, currency = line_key.partition(":")
    role, uid = current_role(), current_user_id()
    issues = accountable.visible_issues().filter(currency=currency)
    returns = accountable.visible_returns().filter(currency=currency)
    if role == "CASHIER":
        issues, returns = issues.filter(issued_by_id=uid), returns.filter(receiver_id=uid)
    if not _is_uuid(employee_id):
        return None
    issues, returns = list(issues.filter(employee_id=employee_id)), list(returns.filter(employee_id=employee_id))
    if not issues and not returns:
        return None
    out = [{"date": i.created_at, "type": "ISSUE", "amount": i.amount, "received_amount": i.received_amount,
            "currency": i.currency, "status": i.status, "purpose": i.purpose, "report_due_on": i.report_due_on,
            "payment_request_id": str(i.request_id)} for i in issues]
    out += [{"date": r.created_at, "type": "RETURN", "amount": r.amount, "received_amount": r.received_amount,
             "currency": r.currency, "status": r.status, "payment_request_id": str(r.request_id)} for r in returns]
    return sorted(out, key=lambda o: o["date"])


# ---------------------------------------------------------------- Расходы: признано и оплачено

ER_KEYS = ("approved", "paid", "expense_recognized", "documents_pending_verification",
           "paid_without_verified_documents", "recognized_unpaid", "refunded")


def expense_recognition(params) -> dict:
    """Срез на текущий момент по заявкам, видимым роли (CEO — все, бухгалтер — свои и назначенные)."""
    cid, is_ceo = current_company_id(), current_role() == "CEO"
    rows, checks = [], []
    totals = defaultdict(lambda: defaultdict(lambda: ZERO))
    broken = 0
    book = defaultdict(lambda: defaultdict(lambda: ZERO))
    for req in requests_sel.visible_requests().exclude(approval_status="DRAFT").order_by("number"):
        t = requests_sel.totals(req)
        if not any(t.get(k) for k in ER_KEYS):
            continue
        cells = {"currency": req.currency, **{k: t.get(k, ZERO) for k in ER_KEYS}}
        rows.append(_row(str(req.pk), str(req.number), "LINE", cells, drill=True))
        for k in ER_KEYS:
            totals[req.currency][k] += cells[k]
        # Тождество канона §10: признано = оплачено − оплачено без документов + признано, не оплачено.
        if cells["expense_recognized"] != (cells["paid"] - cells["paid_without_verified_documents"]
                                           + cells["recognized_unpaid"]):
            broken += 1
        if is_ceo:
            for code in ("1210", "2010"):
                bal = ledger.account_balance(cid, code, payment_request_id=req.pk)
                book[req.currency][code] += bal.amount_by_currency.get(req.currency, ZERO)
    for currency in sorted(totals):
        rows.append(_row(f"TOTAL_{currency}", f"Итого, {currency}", "TOTAL",
                         {"currency": currency, **totals[currency]}))
        if is_ceo:
            checks.append(_check(f"Оплачено без проверенных документов = сальдо 1210 по заявкам, {currency}",
                                 totals[currency]["paid_without_verified_documents"], book[currency]["1210"]))
            checks.append(_check(f"Признано, не оплачено = сальдо 2010 по заявкам, {currency}",
                                 totals[currency]["recognized_unpaid"], book[currency]["2010"]))
    checks.append(_check("Строк с нарушенным тождеством «признано = оплачено − 1210 + 2010»", Decimal(broken),
                         Decimal(0)))
    columns = [_col("currency", "Валюта", "text"), _col("approved", "Утверждено"), _col("paid", "Оплачено"),
               _col("expense_recognized", "Расход признан"),
               _col("documents_pending_verification", "Документы на проверке"),
               _col("paid_without_verified_documents", "Оплачено без проверенных документов (1210)"),
               _col("recognized_unpaid", "Признано, не оплачено (2010)"), _col("refunded", "Возвращено")]
    return _result("expense-recognition", params, columns, rows, checks, ["SNAPSHOT_NOW", "OPERATION_CURRENCY"])


def expense_recognition_drill(params, line_key) -> list[dict] | None:
    req = requests_sel.get_request(line_key) if _is_uuid(line_key) else None
    if req is None:
        return None
    out = [{"date": p.created_at, "type": "PAYMENT", "amount": p.amount, "currency": req.currency,
            "payment_request_id": str(req.pk)} for p in requests_sel.active_payments(request=req)]
    out += [{"date": r.created_at, "type": "REFUND", "amount": r.amount, "currency": req.currency,
             "payment_request_id": str(req.pk)} for r in requests_sel.active_refunds(request=req)]
    out += [{"date": r.created_at, "type": "RECOGNITION", "amount": r.amount, "currency": req.currency,
             "payment_request_id": str(req.pk)} for r in requests_sel.active_recognitions(request=req)]
    return sorted(out, key=lambda o: o["date"])


# ---------------------------------------------------------------- P&L и баланс (только CEO)

def _pnl_amounts(date_from, date_to) -> dict:
    cid = current_company_id()
    out = {}
    for code in INCOME_CODES:
        t = ledger.turnover(cid, code, date_from, date_to)
        out[code] = t["credit"].amount_base - t["debit"].amount_base
    for code in EXPENSE_CODES:
        t = ledger.turnover(cid, code, date_from, date_to)
        out[code] = t["debit"].amount_base - t["credit"].amount_base
    return out


DRILL_LIMIT = 500
_PNL_SINGLE = ("4010", "5020", "6010", "6020", "4020", "6030", "6040", "6090")
_PNL_PAIRS = {"FX_REALIZED": ("4030", "6050"), "FX_UNREALIZED": ("4031", "6051")}


def _pnl_drill_spec(key) -> list[tuple[str, dict]] | None:
    """Какие счета и аналитики стоят за строкой P&L: [(код счёта, отбор)]. Итоги и справочные строки — None."""
    if key in _PNL_SINGLE:
        return [(key, {})]
    if key in _PNL_PAIRS:
        return [(code, {}) for code in _PNL_PAIRS[key]]
    if key.startswith("5010_") and key[5:] in {item for item, _title in BUDGET_ITEMS}:
        return [("5010", {"budget_item": key[5:]})]
    return None


def _ledger_operations(specs, date_from, date_to) -> list[dict]:
    """Строки проводок за период по счетам строки отчёта — те же, из которых сложена её сумма (ledger.account_lines)."""
    cid, out = current_company_id(), []
    for code, analytics in specs:
        for ln in ledger.account_lines(cid, code, date_from, date_to, limit=DRILL_LIMIT, **analytics)["rows"]:
            out.append({"date": ln["entry_date"], "number": ln["entry_number"], "operation_type": ln["operation_type"],
                        "side": ln["side"], "amount": ln["amount"], "currency": ln["currency"],
                        "amount_base": ln["amount_base"], "description": ln["description"], "status": ln["status"],
                        "account": code,
                        "payment_request_id": ln["payment_request_id"] and str(ln["payment_request_id"]),
                        "entry_id": str(ln["entry_id"])})
    return sorted(out, key=lambda o: (o["date"], o["number"]))[:DRILL_LIMIT]


def pnl_drill(params, line_key) -> list[dict] | None:
    specs = _pnl_drill_spec(line_key)
    if specs is None:
        return None
    return _ledger_operations(specs, params["date_from"], params["date_to"])


def balance_sheet_drill(params, line_key) -> list[dict] | None:
    """Обороты счёта за период отчёта: объясняют колонку «Изменение»."""
    known = {r["code"] for r in ledger.trial_balance(current_company_id(), params["date_to"])}
    if line_key not in known:
        return None
    return _ledger_operations([(line_key, {})], params["date_from"], params["date_to"])


def pnl(params) -> dict:
    cid, d1, d2 = current_company_id(), params["date_from"], params["date_to"]
    a = _pnl_amounts(d1, d2)

    def line(key, label, value, kind="LINE"):
        return _row(key, label, kind, {"amount": value}, drill=kind == "LINE" and _pnl_drill_spec(key) is not None)

    rows = [line("4010", "Выручка по проектам (принятые работы)", a["4010"]),
            _row("COGS", "Себестоимость проектов", "SECTION")]
    by_item = ZERO
    for item, title in BUDGET_ITEMS:
        t = ledger.turnover(cid, "5010", d1, d2, budget_item=item)
        value = t["debit"].amount_base - t["credit"].amount_base
        by_item += value
        if value:
            rows.append(line(f"5010_{item}", f"5010 — {title}", value))
    if a["5010"] - by_item:
        rows.append(line("5010_NONE", "5010 — без статьи бюджета", a["5010"] - by_item))
    rows.append(line("5020", "Производственная зарплата", a["5020"]))
    gross = a["4010"] - a["5010"] - a["5020"]
    rows.append(line("GROSS", "Валовая прибыль", gross, "TOTAL"))
    rows.append(line("6010", "Административные расходы", a["6010"]))
    rows.append(line("6020", "Зарплата офиса", a["6020"]))
    operating = gross - a["6010"] - a["6020"]
    rows.append(line("OPERATING", "Операционный результат", operating, "TOTAL"))
    rows.append(line("4020", "Прочие доходы", a["4020"]))
    rows.append(line("6030", "Проценты по займам", a["6030"]))
    rows.append(line("6040", "Банковские комиссии и комиссии обмена", a["6040"]))
    fx_real, fx_unreal = a["4030"] - a["6050"], a["4031"] - a["6051"]
    rows.append(line("FX_REALIZED", "Курсовые разницы реализованные (нетто)", fx_real))
    rows.append(line("FX_UNREALIZED", "Курсовые разницы нереализованные (нетто)", fx_unreal))
    rows.append(line("6090", "Кассовые недостачи / излишки", a["6090"]))
    net = operating + a["4020"] - a["6030"] - a["6040"] + fx_real + fx_unreal - a["6090"]
    rows.append(line("NET", "Финансовый результат", net, "TOTAL"))
    for code, title in (("1210", "Справочно: оплачено без проверенных документов (сальдо 1210)"),
                        ("2010", "Справочно: признано, но не оплачено (сальдо 2010)")):
        rows.append(line(f"MEMO_{code}", title, ledger.account_balance(cid, code, on_date=d2).amount_base, "MEMO"))
    # Независимый путь: изменение сальдо счетов доходов и расходов по оборотно-сальдовой ведомости.
    end = _result_of(ledger.trial_balance(cid, d2))
    start = _result_of(ledger.trial_balance(cid, d1 - dt.timedelta(days=1)))
    checks = [_check("Финансовый результат = изменение сальдо счетов доходов и расходов", net, end - start)]
    return _result("pnl", params, [_col("amount", "Сумма, TJS")], rows, checks, ["BASE_CURRENCY", "YEAR_CLOSE"])


def _result_of(trial) -> Decimal:
    income = sum((r["balance"] for r in trial if r["type"] == "INCOME"), ZERO)
    expense = sum((r["balance"] for r in trial if r["type"] == "EXPENSE"), ZERO)
    return income - expense


SECTIONS = (("ASSET", "ASSETS", "Активы"), ("LIABILITY", "LIABILITIES", "Обязательства"),
            ("EQUITY", "EQUITY", "Капитал"))


def balance_sheet(params) -> dict:
    cid = current_company_id()
    end = ledger.trial_balance(cid, params["date_to"])
    start = {r["code"]: r["balance"] for r in ledger.trial_balance(cid, params["date_from"] - dt.timedelta(days=1))}
    result_end = _result_of(end)
    result_start = _result_of(ledger.trial_balance(cid, params["date_from"] - dt.timedelta(days=1)))
    rows = []
    sums = {}
    for type_, key, title in SECTIONS:
        rows.append(_row(key, title, "SECTION"))
        total_start, total_end = ZERO, ZERO
        for r in (r for r in end if r["type"] == type_):
            s, e = start.get(r["code"], ZERO), r["balance"]
            total_start, total_end = total_start + s, total_end + e
            rows.append(_row(r["code"], f"{r['code']} {r['name']}", "LINE",
                             {"start": s, "end": e, "change": e - s}, drill=True))
        if type_ == "EQUITY":
            # Результат, ещё не перенесённый на 3020 закрытием года, показан отдельной строкой капитала.
            rows.append(_row("CURRENT_RESULT", "Финансовый результат, не перенесённый на 3020", "LINE",
                             {"start": result_start, "end": result_end, "change": result_end - result_start}))
            total_start, total_end = total_start + result_start, total_end + result_end
        rows.append(_row(f"{key}_TOTAL", f"Итого: {title.lower()}", "TOTAL",
                         {"start": total_start, "end": total_end, "change": total_end - total_start}))
        sums[key] = (total_start, total_end)
    checks = [
        _check("Активы = обязательства + капитал (на конец)", sums["ASSETS"][1],
               sums["LIABILITIES"][1] + sums["EQUITY"][1]),
        _check("Активы = обязательства + капитал (на начало)", sums["ASSETS"][0],
               sums["LIABILITIES"][0] + sums["EQUITY"][0]),
    ]
    columns = [_col("start", "На начало периода"), _col("end", "На конец периода"), _col("change", "Изменение")]
    return _result("balance-sheet", params, columns, rows, checks, ["BASE_CURRENCY"])


BUILDERS = {"cash-flow": cash_flow, "cash-accounts": cash_accounts, "accountable": accountable_funds,
            "expense-recognition": expense_recognition, "pnl": pnl, "balance-sheet": balance_sheet}
DRILLS = {"cash-flow": cash_flow_drill, "cash-accounts": cash_accounts_drill, "accountable": accountable_drill,
          "expense-recognition": expense_recognition_drill, "pnl": pnl_drill, "balance-sheet": balance_sheet_drill}

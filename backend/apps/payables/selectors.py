"""Расчёты с поставщиками: накладные (признанный расход), авансы (1210), оплаты, долг (2010), сроки, просрочка.

Источник цифр — показатели заявок, которые ведёт модуль `requests` в одной транзакции с проводками; для директора
дополнительно отдаётся сверка с главной книгой. Видимость: директор — все заявки; бухгалтер — только заявки,
видимые ему (свои и назначенные); остальным ролям раздел не существует.
Денежные займы сюда не входят (счета 2040/2041/2050 — модуль `loans`)."""
import datetime as dt
from decimal import Decimal

from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.timeutils import business_today
from apps.counterparties import selectors as counterparty_selectors
from apps.ledger import selectors as ledger_selectors
from apps.projects import selectors as project_selectors
from apps.requests import selectors as request_selectors

ZERO = Decimal("0.00")
ROLES = ("CEO", "ACCOUNTANT")


def _requests(supplier_id=None):
    """Заявки с поставщиком, по которым были оплаты или признан расход (в пределах видимости роли)."""
    qs = request_selectors.visible_requests_for(current_role(), current_user_id()).filter(
        supplier_id__isnull=False).exclude(paid_total=0, recognized_total=0)
    if supplier_id is not None:
        qs = qs.filter(supplier_id=supplier_id)
    return qs.order_by("number")


def _due_on(req, fact_date, terms_days):
    """Срок оплаты накладной: срок заявки; иначе дата получения + отсрочка поставщика; иначе не определён."""
    if req.due_date:
        return req.due_date
    if terms_days:
        return fact_date + dt.timedelta(days=terms_days)
    return None


def invoices(supplier_id=None, *, overdue=None, today=None) -> list[dict]:
    """Накладные = признанный расход по проверенным документам. Оплаченная часть распределяется по накладным
    заявки в порядке даты получения (сначала ранние) — это только расчёт просрочки, проводок он не создаёт."""
    today = today or business_today()
    reqs = list(_requests(supplier_id))
    if not reqs:
        return []
    terms = {}
    rows = []
    recs = request_selectors.active_recognitions(request_id__in=[r.pk for r in reqs]).select_related(
        "allocation__document").order_by("fact_date", "created_at")
    by_request = {}
    for rec in recs:
        by_request.setdefault(rec.request_id, []).append(rec)
    for req in reqs:
        if req.supplier_id not in terms:
            supplier = counterparty_selectors.get_supplier(req.supplier_id)
            terms[req.supplier_id] = supplier.payment_terms_days if supplier else 0
        settled = req.offset_total
        for rec in by_request.get(req.pk, []):
            covered = min(settled, rec.amount)
            settled -= covered
            unpaid = rec.amount - covered
            due = _due_on(req, rec.fact_date, terms[req.supplier_id])
            is_overdue = bool(unpaid > 0 and due and due < today)
            doc = rec.allocation.document
            rows.append({
                "id": rec.pk, "supplier_id": req.supplier_id, "request_id": req.pk, "request_number": req.number,
                "project_id": req.project_id, "doc_type": doc.doc_type, "number": doc.number,
                "document_date": doc.document_date, "received_on": rec.fact_date, "currency": rec.currency,
                "amount": rec.amount, "paid": covered, "unpaid": unpaid, "due_on": due,
                "due_date_undefined": bool(unpaid > 0 and due is None), "overdue": is_overdue,
                "days_overdue": (today - due).days if is_overdue else 0,
            })
    if overdue is not None:
        rows = [r for r in rows if r["overdue"] == overdue]
    return rows


def _totals(reqs, invoice_rows) -> list[dict]:
    by_currency = {}

    def bucket(currency):
        return by_currency.setdefault(currency, {
            "currency": currency, "invoiced": ZERO, "paid": ZERO, "advances": ZERO, "debt": ZERO, "overdue": ZERO,
            "debt_not_due": ZERO, "debt_due_date_undefined": ZERO, "advances_base": ZERO, "debt_base": ZERO})

    for req in reqs:
        b = bucket(req.currency)
        b["invoiced"] += req.recognized_total
        b["paid"] += req.paid_net
        b["advances"] += req.prepaid
        b["debt"] += req.payable
        b["advances_base"] += req.prepaid_base
        b["debt_base"] += req.payable_base
    for row in invoice_rows:
        b = bucket(row["currency"])
        if row["overdue"]:
            b["overdue"] += row["unpaid"]
        elif row["due_date_undefined"]:
            b["debt_due_date_undefined"] += row["unpaid"]
        else:
            b["debt_not_due"] += row["unpaid"]
    return sorted(by_currency.values(), key=lambda b: b["currency"])


def _overdue_summary(invoice_rows) -> dict:
    late = [r for r in invoice_rows if r["overdue"]]
    oldest = min((r["due_on"] for r in late), default=None)
    return {"oldest_overdue_due_date": oldest, "days_overdue": max((r["days_overdue"] for r in late), default=0)}


def summary(*, overdue=None, today=None) -> list[dict]:
    """Свод по поставщикам: накладные, оплаты, авансы, долг, просрочка — по валютам."""
    reqs = list(_requests())
    rows = invoices(today=today)
    out = []
    for supplier_id in sorted({r.supplier_id for r in reqs}, key=str):
        supplier = counterparty_selectors.get_supplier(supplier_id)
        mine = [r for r in rows if r["supplier_id"] == supplier_id]
        item = {"supplier_id": supplier_id, "supplier_name": supplier.name if supplier else "",
                "totals": _totals([r for r in reqs if r.supplier_id == supplier_id], mine),
                **_overdue_summary(mine)}
        item["has_overdue"] = item["oldest_overdue_due_date"] is not None
        if overdue is None or item["has_overdue"] == overdue:
            out.append(item)
    return sorted(out, key=lambda i: i["supplier_name"])


def supplier_card(supplier_id, *, today=None) -> dict | None:
    """Карточка расчётов с поставщиком. None — поставщика нет (или он не виден роли)."""
    supplier = counterparty_selectors.get_supplier(supplier_id)
    if supplier is None:
        return None
    reqs = list(_requests(supplier.pk))
    rows = invoices(supplier.pk, today=today)
    payments = request_selectors.active_payments(request_id__in=[r.pk for r in reqs]).order_by("paid_on", "created_at")
    if current_role() != "CEO":
        payments = payments.filter(is_confidential=False)
    numbers = {r.pk: r.number for r in reqs}
    projects = []
    for project_id in sorted({r.project_id for r in reqs if r.project_id}, key=str):
        project = project_selectors.get_project(project_id)
        if project is not None:
            projects.append({"id": project.pk, "name": project.name})
    card = {
        "supplier": {"id": supplier.pk, "name": supplier.name, "payment_terms_days": supplier.payment_terms_days,
                     "default_currency": supplier.default_currency_id},
        "scope": "all" if current_role() == "CEO" else "own_requests",
        "totals": _totals(reqs, rows),
        **_overdue_summary(rows),
        "invoices": rows,
        "advances": [{"request_id": r.pk, "request_number": r.number, "currency": r.currency, "amount": r.prepaid}
                     for r in reqs if r.prepaid > 0],
        "payments": [{"id": p.pk, "request_id": p.request_id, "request_number": numbers[p.request_id],
                      "paid_on": p.paid_on, "amount": p.amount, "currency": p.currency} for p in payments],
        "projects": projects,
    }
    if current_role() == "CEO":
        card["ledger_check"] = ledger_check(supplier.pk, reqs)
    return card


def ledger_check(supplier_id, reqs=None) -> dict:
    """Сверка показателей заявок с главной книгой по поставщику (TJS): сальдо 2010 и 1210. Только для директора."""
    reqs = list(_requests(supplier_id)) if reqs is None else reqs
    company_id = current_company_id()
    debt_book = ledger_selectors.account_balance(company_id, "2010", counterparty_id=supplier_id).amount_base
    adv_book = ledger_selectors.account_balance(company_id, "1210", counterparty_id=supplier_id).amount_base
    debt = sum((r.payable_base for r in reqs), ZERO)
    adv = sum((r.prepaid_base for r in reqs), ZERO)
    return {"debt_base": debt, "debt_base_ledger": debt_book, "advances_base": adv, "advances_base_ledger": adv_book,
            "matches": debt == debt_book and adv == adv_book}

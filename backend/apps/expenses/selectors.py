"""Чтение для других модулей (requests, documents)."""
from decimal import Decimal

from .models import ExpenseCategory, RequiredDocumentRule


def get_category(category_id):
    return ExpenseCategory.objects.filter(pk=category_id).first()


def category_by_code(code):
    return ExpenseCategory.objects.filter(code=code).first()


def active_categories():
    return ExpenseCategory.objects.filter(is_active=True)


def required_documents(category_id, amount_base: Decimal, payment_form: str = "ANY"):
    """Требования к комплекту документов для суммы и формы оплаты.

    Возвращает {"required": [doc_type…], "alternatives": [doc_type…], "acknowledgement_allowed": bool}.
    Комплект полон, если есть все required и хотя бы один из alternatives (когда список не пуст).
    """
    required, alternatives, ack_allowed = [], [], False
    rules = RequiredDocumentRule.objects.filter(category_id=category_id, payment_form__in=["ANY", payment_form])
    for rule in rules.order_by("doc_type"):
        if rule.doc_type == "ACKNOWLEDGEMENT":
            if rule.max_amount is not None and amount_base > rule.max_amount:
                continue  # расписка сверх лимита не принимается
            ack_allowed = True
        if rule.requirement == "REQUIRED":
            required.append(rule.doc_type)
        elif rule.requirement == "ALTERNATIVE":
            alternatives.append(rule.doc_type)
        elif rule.requirement == "CONDITIONAL" and rule.min_amount is not None and amount_base >= rule.min_amount:
            required.append(rule.doc_type)
    return {"required": required, "alternatives": alternatives, "acknowledgement_allowed": ack_allowed}


def _fact_month(row):
    day = row["fact_date"] or row["entry_date"]
    return day.year, day.month


def admin_plan_fact(company_id, year: int) -> dict:
    """План (утверждённая версия) и факт по категориям ADMINISTRATIVE и месяцам, TJS.
    Факт — признанный расход 6010 (проверенные документы, №37) по фактической дате получения (`fact_date`);
    сторно уменьшает факт. Оплаты без документов в факт не входят (канон §9.2). Только CEO."""
    import datetime as dt
    from collections import defaultdict

    from apps.ledger import selectors as ledger_selectors

    from .models import AdminBudget, AdminBudgetStatus, CategoryKind

    zero = Decimal("0.00")
    budget = AdminBudget.objects.filter(year=year, status=AdminBudgetStatus.APPROVED).first()
    plan = defaultdict(lambda: zero)
    if budget:
        for line in budget.lines.all():
            plan[(line.category_id, line.month)] += line.amount
    fact = defaultdict(lambda: zero)
    data = ledger_selectors.account_lines(company_id, "6010", dt.date(year, 1, 1), None)
    for row in data["rows"]:
        y, m = _fact_month(row)
        if y == year:
            fact[(row["expense_category_id"], m)] += row["signed_base"]
    cats = ExpenseCategory.objects.filter(kind=CategoryKind.ADMINISTRATIVE).order_by("sort_order", "code")
    known = {c.pk for c in cats}
    rows = []
    for cat in cats:
        months = [{"month": m, "plan": plan[(cat.pk, m)], "fact": fact[(cat.pk, m)]} for m in range(1, 13)]
        p, f = sum(x["plan"] for x in months), sum(x["fact"] for x in months)
        rows.append({"category_id": cat.pk, "code": cat.code, "name": cat.name, "months": months,
                     "plan": p, "fact": f, "deviation": f - p})
    other = sum((v for (c, _), v in fact.items() if c not in known), zero)
    plan_total = sum(r["plan"] for r in rows)
    fact_total = sum(r["fact"] for r in rows) + other
    return {"year": year, "budget_id": budget.pk if budget else None, "version": budget.version if budget else None,
            "categories": rows, "fact_without_admin_category": other,
            "plan_total": plan_total, "fact_total": fact_total, "deviation_total": fact_total - plan_total}


def fixed_assets(company_id) -> list[dict]:
    """Реестр долгосрочных активов (1500) по проводкам главной книги: актив = заявка + категория.
    Стоимость — сальдо 1500 по строкам (сторно уменьшает). Амортизации в v1 нет (FM-8)."""
    from collections import OrderedDict

    from apps.ledger import selectors as ledger_selectors

    data = ledger_selectors.account_lines(company_id, "1500", None, None)
    groups = OrderedDict()
    for row in data["rows"]:
        k = (row["payment_request_id"], row["expense_category_id"])
        g = groups.setdefault(k, {"payment_request_id": k[0], "expense_category_id": k[1], "project_id": None,
                                  "first_date": row["fact_date"] or row["entry_date"], "cost": Decimal("0.00"),
                                  "entries": []})
        g["project_id"] = g["project_id"] or row["project_id"]
        g["cost"] += row["signed_base"]
        g["entries"].append({"entry_id": row["entry_id"], "entry_number": row["entry_number"],
                             "operation_type": row["operation_type"], "entry_date": row["entry_date"],
                             "fact_date": row["fact_date"], "amount_base": row["signed_base"]})
    names = dict(ExpenseCategory.objects.values_list("pk", "name"))
    return [{**g, "category_name": names.get(g["expense_category_id"], "")} for g in groups.values()]

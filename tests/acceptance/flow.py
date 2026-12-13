"""Сквозные сценарии через HTTP API: независимая приёмка заявок, подотчёта, поступлений (AGENT-05).

Команды выполняются настоящими запросами от имени ролей; состояние книги читается напрямую из строк проводок
(`EntryLine.unscoped`), а не через селекторы владельцев модулей.
"""

import uuid
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from security.world import build_treasury_world, build_world

D = Decimal
API = "/api/v1"
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")


def _id(obj) -> str:
    return str(obj["id"] if isinstance(obj, dict) else obj.pk)


def key() -> str:
    return f"qa-{uuid.uuid4()}"


def pdf(marker: str | None = None) -> bytes:
    """Маленький уникальный PDF: содержимое различается, чтобы не срабатывал контроль дубликатов."""
    marker = marker or uuid.uuid4().hex
    return (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\n"
        b"% " + marker.encode() + b"\ntrailer<</Root 1 0 R>>\n%%EOF\n"
    )


def ledger_balance(company, code, *, request_id=None, project_id=None, counterparty_id=None, base=True) -> Decimal:
    """Сальдо счёта (дебет − кредит) по строкам проводок; для пассивных счетов вызывающий меняет знак."""
    from apps.ledger.models import EntryLine

    qs = EntryLine.unscoped.filter(company_id=company.pk, account_code=code)
    if request_id:
        qs = qs.filter(payment_request_id=request_id)
    if project_id:
        qs = qs.filter(project_id=project_id)
    if counterparty_id:
        qs = qs.filter(counterparty_id=counterparty_id)
    total = D("0.00")
    for side, amount, amount_base in qs.values_list("side", "amount", "amount_base"):
        value = amount_base if base else amount
        total += value if side == "DEBIT" else -value
    return total


def ledger_ops(company):
    """Счётчик проводок компании по operation_type (проведённые и сторнированные)."""
    from collections import Counter

    from apps.ledger.models import JournalEntry

    return Counter(JournalEntry.unscoped.filter(company_id=company.pk).values_list("operation_type", flat=True))


def book_is_balanced(company, expect=None) -> bool:
    """Строгая проверка главной книги (замечание AGENT-02 к A5-01: прежняя версия проходила при нуле проводок).

    Требует: проводки есть; в каждой не меньше двух строк с положительными суммами; каждая проводка
    сбалансирована в TJS отдельно; строки в TJS имеют курс 1 и amount == amount_base; книга сбалансирована.
    expect — {operation_type: количество}: количество проводок каждого перечисленного типа совпадает точно.
    Нарушение — AssertionError с причиной, а не тихое False.
    """
    from apps.ledger.models import EntryLine, JournalEntry

    entries = list(JournalEntry.unscoped.filter(company_id=company.pk).values_list("id", "operation_type"))
    assert entries, "в книге нет ни одной проводки: баланс пустой книги ничего не доказывает"
    per_entry = {}
    total = D("0.00")
    rows = EntryLine.unscoped.filter(company_id=company.pk).values_list(
        "entry_id", "side", "currency", "amount", "amount_base", "fx_rate"
    )
    for entry_id, side, cur, amount, base, rate in rows:
        assert amount > 0 and base > 0, (entry_id, amount, base)
        if cur == "TJS":
            assert amount == base and rate == 1, (entry_id, amount, base, rate)
        n, bal = per_entry.get(entry_id, (0, D("0.00")))
        signed = base if side == "DEBIT" else -base
        per_entry[entry_id] = (n + 1, bal + signed)
        total += signed
    for entry_id, op in entries:
        n, bal = per_entry.get(entry_id, (0, D("0.00")))
        assert n >= 2, f"проводка {op} {entry_id}: строк {n}"
        assert bal == 0, f"проводка {op} {entry_id} не сбалансирована: {bal}"
    assert total == 0, total
    if expect:
        ops = ledger_ops(company)
        wrong = {op: (ops.get(op, 0), want) for op, want in expect.items() if ops.get(op, 0) != want}
        assert not wrong, f"количество проводок (факт, ожидалось): {wrong}"
    return True


class Flow:
    def __init__(self, company, users, api_client_for, transfers=False):
        self.company, self.users, self._mk = company, users, api_client_for
        self.clients = {}
        self.w = build_treasury_world(company, users, with_transfers=transfers)
        self.w.update(build_world(company, users["CEO"]))
        self.w["project_category"] = self.w["category"]
        # Административная категория: заявка без проекта (расход 6010).
        self.w["category"] = self.ok(
            "CEO", "POST", "/expense-categories", {"code": "QA_ADM", "name": "Канцелярия QA", "kind": "ADMINISTRATIVE"}
        )

    def client(self, who):
        ident = who if isinstance(who, str) else str(who.pk)
        if ident not in self.clients:
            self.clients[ident] = self._mk(self.users[who] if isinstance(who, str) else who)
        return self.clients[ident]

    def call(self, who, method, path, body=None, expect=None, idem=None):
        extra = {}
        if method.upper() != "GET":
            extra["HTTP_IDEMPOTENCY_KEY"] = idem or key()
        resp = getattr(self.client(who), method.lower())(API + path, body or {}, format="json", **extra)
        if expect is not None:
            want = expect if isinstance(expect, tuple) else (expect,)
            assert resp.status_code in want, f"{who} {method} {path}: {resp.status_code} {resp.content[:600]!r}"
        return resp

    def ok(self, who, method, path, body=None, idem=None):
        resp = self.call(who, method, path, body, idem=idem)
        assert resp.status_code < 400, f"{who} {method} {path}: {resp.status_code} {resp.content[:600]!r}"
        return resp.json() if resp.content else {}

    # ------------------------------------------------------------------ заявки
    def new_request(self, who="REQUESTER", amount="300.00", project=False, category=None, submit=True, **extra):
        body = {
            "purpose": "QA: закупка кабеля",
            "expense_category_id": _id(category or (self.w["project_category"] if project else self.w["category"])),
            "requested_amount": amount,
            "supplier_id": str(self.w["supplier"].pk),
            "items": [{"name": "Кабель UTP", "quantity": "1", "unit": "бухта", "price": amount}],
            **extra,
        }
        if project:
            body["project_id"] = str(self.w["project"].pk)
        req = self.ok(who, "POST", "/payment-requests", body)
        if submit:
            req = self.ok(who, "POST", f"/payment-requests/{req['id']}/submit")
        return req

    def approve(self, rid, **body):
        return self.ok("CEO", "POST", f"/payment-requests/{rid}/approve", body)

    def approved(self, who="REQUESTER", amount="300.00", **kw):
        approve_body = kw.pop("approve", {})
        req = self.new_request(who, amount, **kw)
        return self.approve(req["id"], **approve_body)

    def pay(self, rid, amount, who="CASHIER", account="office", expect=None, **extra):
        body = {"source_money_account_id": str(self.w[account].pk), "amount": amount, **extra}
        if expect is not None:
            return self.call(who, "POST", f"/payment-requests/{rid}/payments", body, expect=expect)
        return self.ok(who, "POST", f"/payment-requests/{rid}/payments", body)

    def upload(self, who, content=None, name="doc.pdf"):
        client = self.client(who)
        f = SimpleUploadedFile(name, content or pdf(), content_type="application/pdf")
        resp = client.post(API + "/documents/files", {"file": f}, format="multipart")
        assert resp.status_code == 201, resp.content[:500]
        return resp.json()

    def register_doc(self, rid, amount, who="REQUESTER", expect=None, file_ids=None, **extra):
        from apps.ledger.services import business_today

        if file_ids is None:
            file_ids = [self.upload(who)["id"]]
        body = {
            "file_ids": file_ids,
            "doc_type": "WAYBILL",
            "number": f"Н-{uuid.uuid4().hex[:8]}",
            "document_date": str(business_today()),
            "amount": amount,
            "received_on": str(business_today()),
            "confirms_receipt": True,
            **extra,
        }
        if expect is not None:
            return self.call(who, "POST", f"/payment-requests/{rid}/documents", body, expect=expect)
        return self.ok(who, "POST", f"/payment-requests/{rid}/documents", body)

    def verify(self, rid, doc_id, who="CEO", result="VERIFIED", expect=None, **extra):
        body = {"result": result, **extra}
        path = f"/payment-requests/{rid}/documents/{doc_id}/verify"
        if expect is not None:
            return self.call(who, "POST", path, body, expect=expect)
        return self.ok(who, "POST", path, body)

    def card(self, rid, who="CEO"):
        return self.ok(who, "GET", f"/payment-requests/{rid}")

    def totals(self, rid, who="CEO") -> dict:
        return {k: D(v) for k, v in self.card(rid, who)["totals"].items() if v is not None}

    # ------------------------------------------------------------------ книга и казначейство
    def bal(self, code, **kw) -> Decimal:
        return ledger_balance(self.company, code, **kw)

    def account_balance(self, name) -> Decimal:
        """Остаток счёта по книге: сальдо строк с этим money_account_id (в валюте счёта)."""
        from apps.ledger.models import EntryLine

        total = D("0.00")
        rows = EntryLine.unscoped.filter(company_id=self.company.pk, money_account_id=self.w[name].pk)
        for side, amount in rows.values_list("side", "amount"):
            total += amount if side == "DEBIT" else -amount
        return total

    def summary(self) -> dict:
        return self.ok("CEO", "GET", "/treasury/summary")

    def reserved(self, rid=None) -> Decimal:
        rows = self.ok("CEO", "GET", "/reservations")["results"]
        if rid:
            rows = [r for r in rows if r.get("payment_request_id") == rid]
        return sum((D(r["amount"]) for r in rows if r.get("status", "ACTIVE") == "ACTIVE"), D("0.00"))

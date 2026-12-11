"""Мир вымышленных объектов для независимых проверок модулей AGENT-03 (создаётся через их сервисы под CEO)."""

import uuid
from decimal import Decimal

from apps.core.context import company_context

NOBODY = str(uuid.UUID(int=0xDEAD))  # id, которого нет ни в одной компании


def build_world(company, ceo) -> dict:
    from apps.counterparties import services as cp
    from apps.expenses import services as ex
    from apps.projects import services as pr

    with company_context(company.pk, user_id=ceo.pk, role="CEO"):
        supplier, _ = cp.create_supplier(
            {"name": "ООО «Поставщик-QA»", "tax_id": "010099887", "phone": "+992900000001"}
        )
        customer, _ = cp.create_customer({"name": "ООО «Заказчик-QA»", "tax_id": "020011223"})
        category = ex.create_category(
            {"code": "QA_MAT", "name": "Материалы QA", "kind": "PROJECT", "budget_item": "MATERIALS"}
        )
        planned, _ = pr.create_project(name="Объект QA — план", customer_id=customer.pk)
        suspended, _ = pr.create_project(name="Объект QA — пауза")
        pr.change_status(suspended.pk, "activate")
        pr.change_status(suspended.pk, "suspend", "ожидание")
        project, _ = pr.create_project(name="Объект QA — активный", customer_id=customer.pk)
        pr.change_status(project.pk, "activate")
        contract, _ = pr.create_contract(project, {"number": "Д-QA-1", "amount": Decimal("10000.00")})
        lines = [
            {"budget_item": "MATERIALS", "amount": Decimal("1000.00")},
            {"budget_item": "LABOR", "amount": Decimal("500.00")},
        ]
        budget, _ = pr.create_budget(project, lines, 80)
        budget = pr.approve_budget(budget.pk)
        draft, _ = pr.create_budget(project, lines, 80)
    return {
        "supplier": supplier,
        "customer": customer,
        "category": category,
        "project": project,
        "project_planned": planned,
        "project_suspended": suspended,
        "contract": contract,
        "budget": budget,
        "budget_draft": draft,
    }


def path_for(route, entry, world=None, pk=None) -> str:
    """Путь маршрута с подставленным id объекта мира (или явным pk), действием и строкой запроса."""
    import re

    path = route.path
    if "<uuid:" in route.pattern:
        ident = pk if pk is not None else world[entry["obj"]].pk
        path = "/" + re.sub(r"<uuid:\w+>", str(ident), route.pattern)
        path = re.sub(r"<slug:\w+>", entry.get("action", "x"), path)
    query = entry.get("query")
    if query:
        path += query(world) if callable(query) else query
    return path


def call(client, method, path, body=None):
    extra = {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())} if method.upper() != "GET" else {}
    return getattr(client, method.lower())(path, body or {}, format="json", **extra)


# --------------------------------------------------------------------------- казначейство (AGENT-02)

HOME_AMOUNT = Decimal("777123.45")  # приметные суммы: их появление в ответе не-CEO — утечка
ONHAND_AMOUNT = Decimal("50321.07")


def as_user(user):
    return company_context(user.company_id, user_id=user.pk, role=user.role)


def tkey() -> str:
    return f"qa-{uuid.uuid4()}"


def set_fx_limits(company, per_operation="1000000.00", per_day="5000000.00"):
    """Лимиты обмена для не-директора. Без них (строгий вариант до решения директора) обменивает только CEO."""
    from decimal import Decimal

    from apps.core.models import CompanySettings
    from apps.core.selectors import get_settings

    get_settings(company.pk)
    CompanySettings.unscoped.filter(company_id=company.pk).update(
        fx_exchange_limit_per_operation=per_operation and Decimal(per_operation),
        fx_exchange_limit_per_day=per_day and Decimal(per_day),
    )


def adjust(company, ceo, target_type, target_id, reason="QA: решение директора", corrected=None, requester=None):
    """Корректировка штатным путём: запрос → утверждение CEO → проведение. Возвращает AdjustmentRequest."""
    from apps.adjustments import services as adj

    who = requester or ceo
    with as_user(who):
        req = adj.request_adjustment(company_id=company.pk, actor_id=who.pk, target_type=target_type,
                                     target_id=target_id, reason=reason, idempotency_key=tkey(),
                                     corrected_data=corrected)  # fmt: skip
    with as_user(ceo):
        return adj.approve_adjustment(company_id=company.pk, actor_id=ceo.pk, adjustment_id=req.pk)


def build_treasury_world(company, users, with_transfers=True) -> dict:
    """Счета всех видов с остатками и передачи во всех состояниях. Только через сервисы владельца."""
    from apps.ledger.services import business_today
    from apps.treasury import services as tr

    ceo, cashier, accountant = users["CEO"], users["CASHIER"], users["ACCOUNTANT"]
    today = business_today()
    set_fx_limits(company)

    def mk(kind, name, currency="TJS", responsible=None):
        return tr.create_money_account(
            company_id=company.pk,
            actor_id=ceo.pk,
            kind=kind,
            name=name,
            currency=currency,
            responsible_user_id=responsible and responsible.pk,
        )

    def fund(acc, amount, fx_rate=None):
        tr.set_opening_balance(
            company_id=company.pk,
            actor_id=ceo.pk,
            money_account_id=acc.pk,
            amount=Decimal(amount),
            entry_date=today,
            idempotency_key=tkey(),
            fx_rate=fx_rate,
        )

    w: dict = {"today": today}
    with as_user(ceo):
        w["onhand"] = mk("CEO_ON_HAND", "Секретный счёт QA-1005")
        w["home"] = mk("HOME_CASH", "Секретная домашняя касса QA-1010")
        w["home_usd"] = mk("HOME_CASH", "Секретная домашняя касса USD QA", "USD")
        w["office"] = mk("OFFICE_CASH", "Офисная касса QA", responsible=cashier)
        w["office_usd"] = mk("OFFICE_CASH", "Офисная касса USD QA", "USD", cashier)
        w["bank"] = mk("BANK", "Банк QA", responsible=accountant)
        w["adv"] = mk("ACCOUNTABLE", "Подотчёт бухгалтера QA", responsible=accountant)
        fund(w["onhand"], ONHAND_AMOUNT)
        fund(w["home"], HOME_AMOUNT)
        fund(w["home_usd"], "3000.00", Decimal("10.50000000"))
        fund(w["office"], "10000.00")
        fund(w["office_usd"], "1000.00", Decimal("10.50000000"))
        fund(w["bank"], "20000.00")
    if not with_transfers:
        return w

    def transfer(actor, src, dst, amount):
        with as_user(actor):
            return tr.create_transfer(
                company_id=company.pk,
                actor_id=actor.pk,
                from_account_id=src.pk,
                to_account_id=dst.pk,
                amount=Decimal(amount),
                purpose="QA: передача",
                idempotency_key=tkey(),
            )

    def send(actor, t):
        with as_user(actor):
            return tr.send_transfer(company_id=company.pk, actor_id=actor.pk, transfer_id=t.pk, idempotency_key=tkey())

    w["t_created"] = transfer(cashier, w["office"], w["bank"], "100.00")
    w["t_sent"] = send(cashier, transfer(cashier, w["office"], w["bank"], "200.00"))
    t = send(cashier, transfer(cashier, w["office"], w["bank"], "300.00"))
    with as_user(accountant):
        w["t_disc"] = tr.confirm_transfer(
            company_id=company.pk,
            actor_id=accountant.pk,
            transfer_id=t.pk,
            received_amount=Decimal("250.00"),
            idempotency_key=tkey(),
        )
    w["t_ceo"] = send(ceo, transfer(ceo, w["onhand"], w["office"], "400.00"))
    with as_user(ceo):
        w["t_instant"] = tr.instant_transfer(
            company_id=company.pk,
            actor_id=ceo.pk,
            from_account_id=w["home"].pk,
            to_account_id=w["onhand"].pk,
            amount=Decimal("500.00"),
            purpose="QA: мгновенная",
            idempotency_key=tkey(),
        )
    return w


def strip_volatile(payload):
    """Тело ответа без полей, которые законно различаются между запросами (идентификатор запроса и т. п.)."""
    if isinstance(payload, dict):
        return {
            k: strip_volatile(v) for k, v in payload.items() if k not in ("request_id", "trace_id", "timestamp")
        }
    if isinstance(payload, list):
        return [strip_volatile(v) for v in payload]
    return payload

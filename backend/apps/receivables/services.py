"""Поступления от заказчиков, приёмка работ, возврат аванса. Только CEO. Проводки — через treasury и ledger."""
import dataclasses
from decimal import ROUND_HALF_UP, Decimal

from django.db import connection, transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.numbering import next_number
from apps.core.timeutils import business_today
from apps.ledger import selectors as ledger_selectors
from apps.ledger import services as ledger
from apps.ledger.services import Line
from apps.projects import selectors as project_selectors
from apps.projects import services as project_services
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

from . import selectors
from .models import AllocationTarget, CustomerReceipt, CustomerRefund, ReceiptAllocation, ReceiptKind, WorkAcceptance

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
BASE = "TJS"
RECEIPT_KINDS = (ReceiptKind.ADVANCE, ReceiptKind.PARTIAL, ReceiptKind.STAGE, ReceiptKind.FINAL)
# Наличные от заказчика всегда приходят на 1005 «Деньги у генерального директора», безналичные — на банк (§9.1).
METHOD = {"CEO_ON_HAND": "CASH", "BANK": "NONCASH"}
SOURCE_RECEIPT, SOURCE_ACCEPTANCE, SOURCE_REFUND = "customer_receipt", "work_acceptance", "customer_refund"


def err(code, message, status=422):
    return DomainError(code, message, status=status)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _require_ceo():
    if current_role() != "CEO":
        raise not_found()  # для остальных ролей ресурсов модуля не существует


def _amount(value) -> Decimal:
    if isinstance(value, float):
        raise err("invalid_amount", "float запрещён для денежных сумм")
    value = Decimal(str(value))
    if not value.is_finite() or value != value.quantize(CENT) or value <= 0:
        raise err("invalid_amount", "Сумма должна быть положительной, не более двух знаков")
    return value


def _share(base_total, part, whole) -> Decimal:
    if whole <= 0 or part >= whole:
        return base_total
    return (base_total * part / whole).quantize(CENT, rounding=ROUND_HALF_UP)


def _contract(contract_id, stage_id=None):
    """Договор с заказчиком; расчёты по договору сериализуются блокировкой (после неё читаются сальдо)."""
    contract = project_selectors.get_contract(contract_id)
    if contract is None:
        raise err("unknown_contract", "Договор не найден")
    project = project_selectors.get_project(contract.project_id)
    if project.customer_id is None:
        raise err("customer_required", "У проекта не указан заказчик")
    stage = None
    if stage_id:
        stage = project_selectors.get_stage(stage_id, contract.pk)
        if stage is None:
            raise err("unknown_stage", "Этап не относится к договору")
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"receivables:{contract.pk}"])
    return contract, project, stage


def _date(value, name):
    value = value or business_today()
    if value > business_today():
        raise err("invalid_date", f"Дата не может быть в будущем: {name}")
    return value


def _rate(currency, on_date, fx_rate=None) -> Decimal:
    if currency == BASE:
        return Decimal("1")
    rate = Decimal(str(fx_rate)) if fx_rate else treasury.get_rate(current_company_id(), currency, on_date)
    if rate is None or rate <= 0:
        raise err("fx_rate_required", "Не задан курс валюты на дату операции")
    return rate


def _to_base(amount, rate) -> Decimal:
    return (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)


def _lock_contracts(contract_ids):
    """Расчёты по договорам сериализуются advisory-блокировками в едином порядке (по возрастанию id)."""
    with connection.cursor() as cur:
        for cid in sorted({str(c) for c in contract_ids}):
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"receivables:{cid}"])


def _parse_allocations(raw, customer_id, currency, amount):
    """Явное распределение CEO (№82). Проверки — после блокировки договоров, по их текущим позициям."""
    if not isinstance(raw, (list, tuple)) or not raw:
        raise err("allocation_required", "Укажите распределение поступления")
    items = []
    for a in raw:
        target = (a or {}).get("target")
        if target not in (AllocationTarget.RECEIVABLE, AllocationTarget.ADVANCE):
            raise err("invalid_allocation", "Назначение распределения: RECEIVABLE или ADVANCE")
        acceptance = None
        if a.get("work_acceptance_id"):
            if target != AllocationTarget.RECEIVABLE:
                raise err("invalid_allocation", "Приёмка указывается только для погашения задолженности")
            acceptance = WorkAcceptance.objects.filter(pk=a["work_acceptance_id"]).first()
            if acceptance is None:
                raise err("unknown_acceptance", "Приёмка работ не найдена")
            if a.get("contract_id") and str(a["contract_id"]) != str(acceptance.contract_id):
                raise err("invalid_allocation", "Приёмка не относится к указанному договору")
            contract_id = acceptance.contract_id
        else:
            contract_id = a.get("contract_id")
        contract = project_selectors.get_contract(contract_id) if contract_id else None
        if contract is None:
            raise err("unknown_contract", "Договор не найден")
        project = project_selectors.get_project(contract.project_id)
        if str(project.customer_id) != str(customer_id):
            raise err("invalid_allocation", "Договор относится к другому заказчику")
        if contract.currency_id != currency:
            raise err("currency_mismatch", "Валюта договора не совпадает с валютой поступления")
        items.append({"target": target, "contract": contract, "project": project, "acceptance": acceptance,
                      "amount": _amount(a.get("amount"))})
    if sum((x["amount"] for x in items), ZERO) != amount:
        raise err("allocation_sum_mismatch", "Сумма распределения должна равняться сумме поступления")
    return items


def allocation_summary(customer_id, currency):
    _require_ceo()
    return selectors.customer_allocation_summary(customer_id, currency)


@transaction.atomic
def register_receipt(data: dict, idempotency_key: str):
    """Поступление от заказчика (№82, вариант В). При открытой дебиторке заказчика распределяет CEO явно:
    в погашение (Кт 1200), в аванс (Кт 2020) или частично; без автоматики. Одна проводка, аванс — не доход."""
    _require_ceo()
    found = CustomerReceipt.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    contract = project_selectors.get_contract(data.get("contract_id")) if data.get("contract_id") else None
    raw = data.get("allocations")
    if contract is None and raw:
        first = raw[0] or {}
        acc_row = (WorkAcceptance.objects.filter(pk=first.get("work_acceptance_id")).first()
                   if first.get("work_acceptance_id") else None)
        contract = project_selectors.get_contract(acc_row.contract_id if acc_row else first.get("contract_id"))
    if contract is None:
        raise err("unknown_contract", "Договор не найден")
    project = project_selectors.get_project(contract.project_id)
    if project.customer_id is None:
        raise err("customer_required", "У проекта не указан заказчик")
    customer_id, currency = project.customer_id, contract.currency_id
    stage = None
    if data.get("stage_id"):
        stage = project_selectors.get_stage(data["stage_id"], contract.pk)
        if stage is None:
            raise err("unknown_stage", "Этап не относится к договору")
    kind = data["kind"]
    if kind not in RECEIPT_KINDS:
        raise err("invalid_kind", "Недопустимый вид поступления")
    amount = _amount(data["amount"])
    # Блокируются все договоры заказчика в валюте: решение о распределении принимается по согласованной картине.
    customer_contracts = project_selectors.customer_contracts(customer_id, currency)
    _lock_contracts([c.pk for c in customer_contracts] + [contract.pk])
    found = CustomerReceipt.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    open_debt = {str(c.pk): selectors.contract_position(c.pk).receivable for c in customer_contracts}
    has_debt = any(v > 0 for v in open_debt.values())
    if raw:
        items = _parse_allocations(raw, customer_id, currency, amount)
    elif has_debt:
        raise err("allocation_required",
                  "У заказчика есть открытая задолженность: распределите поступление между долгом и авансом")
    else:
        items = [{"target": AllocationTarget.ADVANCE, "contract": contract, "project": project, "acceptance": None,
                  "amount": amount}]
    per_contract = {}
    for x in items:
        if x["target"] == AllocationTarget.RECEIVABLE:
            per_contract[str(x["contract"].pk)] = per_contract.get(str(x["contract"].pk), ZERO) + x["amount"]
    for cid, part in per_contract.items():
        if part > open_debt.get(cid, ZERO):
            raise err("allocation_exceeds_receivable", "Погашение больше открытой задолженности по договору")
    for x in items:
        if x["acceptance"] is not None:
            open_part = {r["work_acceptance_id"]: r["open_amount"]
                         for r in selectors.open_acceptances(x["contract"])}.get(str(x["acceptance"].pk), ZERO)
            if x["amount"] > open_part:
                raise err("allocation_exceeds_receivable", "Погашение больше неоплаченной части приёмки")
    if kind == ReceiptKind.ADVANCE and per_contract:
        raise err("kind_mismatch", "Вид «аванс» не может гасить задолженность — выберите вид оплаты")
    received_on = _date(data.get("received_on"), "received_on")
    company_id, uid = current_company_id(), current_user_id()
    try:
        account = treasury_selectors.get_account(company_id, uid, data["money_account_id"])
    except DomainError as exc:
        raise err("unknown_account", "Счёт не найден") from exc
    if account.kind not in METHOD:
        raise err("invalid_account", "Наличные от заказчика приходят на счёт «Деньги у генерального директора», "
                                     "безналичные — на банковский счёт")
    if account.currency != currency:
        raise err("currency_mismatch", "Валюта счёта не совпадает с валютой договора")
    rate = _rate(currency, received_on, data.get("fx_rate"))
    settle = currency != BASE and bool(per_contract)
    # Валютная дебиторка гасится по балансовой стоимости (курс признания), разница — 4030/6050 (находка R2).
    carrying = {}
    if settle:
        for cid in per_contract:
            pos = selectors.contract_position(cid)
            carrying[cid] = {"left": pos.receivable, "left_base": pos.receivable_base}
    credits, rows = [], []
    for x in items:
        analytics = {"counterparty_id": customer_id, "project_id": x["project"].pk}
        fx = {} if currency == BASE else {"fx_rate": rate, "fx_rate_source": "MANUAL"}
        if x["target"] == AllocationTarget.RECEIVABLE:
            if currency == BASE:
                base = x["amount"]
            else:
                c = carrying[str(x["contract"].pk)]
                base = (c["left_base"] if x["amount"] == c["left"] else
                        (c["left_base"] * x["amount"] / c["left"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                c["left"] -= x["amount"]
                c["left_base"] -= base
            credits.append(Line("1200", "CREDIT", x["amount"], currency, amount_base=base, **fx, **analytics))
        else:
            base = _to_base(x["amount"], rate)
            credits.append(Line("2020", "CREDIT", x["amount"], currency,
                                amount_base=None if currency == BASE else base, **fx, **analytics))
        rows.append((x, base))
    if currency != BASE and not settle:
        # Единый курс; копейка округления — на последней строке, чтобы дебет совпал с кредитами.
        total_base = _to_base(amount, rate)
        drift = total_base - sum((b for _, b in rows), ZERO)
        if drift:
            x, b = rows[-1]
            rows[-1] = (x, b + drift)
            credits[-1] = dataclasses.replace(credits[-1], amount_base=b + drift)
    receivable_part = sum((x["amount"] for x, _ in rows if x["target"] == AllocationTarget.RECEIVABLE), ZERO)
    receivable_base = sum((b for x, b in rows if x["target"] == AllocationTarget.RECEIVABLE), ZERO)
    advance_part, advance_base = amount - receivable_part, sum((b for _, b in rows), ZERO) - receivable_base
    receipt_base = _to_base(amount, rate) if settle else receivable_base + advance_base
    number = next_number("customer_receipt")
    receipt = CustomerReceipt(company_id=company_id)
    entry = treasury.receive_to_account(
        amount=amount, operation_type="CUST_PAYMENT" if receivable_part > 0 else "CUST_ADVANCE",
        idempotency_key=f"receipt:{idempotency_key}", description=f"Поступление от заказчика №{number}",
        credit_line=credits[0], extra_credit_lines=credits[1:], source_type=SOURCE_RECEIPT, source_id=receipt.pk,
        settle_at_rate=settle, fx_analytics={"counterparty_id": customer_id, "project_id": project.pk},
        company_id=company_id, actor_id=uid, money_account_id=account.pk, entry_date=received_on)
    receipt = CustomerReceipt.objects.create(
        pk=receipt.pk, number=number, customer_id=customer_id, project=project, contract=contract,
        stage=stage, kind=kind, method=METHOD[account.kind], money_account_id=account.pk,
        received_on=received_on, amount=amount, currency=currency, amount_base=receipt_base,
        receivable_part=receivable_part, receivable_base=receivable_base, advance_part=advance_part,
        advance_base=advance_base, payment_entry=entry if receivable_part > 0 else None,
        advance_entry=entry if advance_part > 0 else None, comment=data.get("comment", ""),
        created_by_id=uid, idempotency_key=idempotency_key)
    for x, base in rows:
        ReceiptAllocation.objects.create(
            company_id=company_id, receipt=receipt, contract=x["contract"], project=x["project"],
            work_acceptance=x["acceptance"], target=x["target"], amount=x["amount"], amount_base=base)
    audit.record("receivables.receipt_registered", object_type="customer_receipt", object_id=receipt.pk,
                 data={"number": number, "kind": kind, "method": receipt.method,
                       "decision": "CEO_ALLOCATION" if raw else ("NO_OPEN_DEBT_ADVANCE"),
                       "allocations": [{"target": x["target"], "contract_id": str(x["contract"].pk),
                                        "work_acceptance_id": str(x["acceptance"].pk) if x["acceptance"] else None,
                                        "amount": str(x["amount"])} for x, _ in rows]})
    return receipt, True


@transaction.atomic
def accept_work(data: dict, idempotency_key: str):
    """Приёмка работ: Дт 1200 / Кт 4010; в той же транзакции аванс зачитывается автоматически (Дт 2020 / Кт 1200)."""
    _require_ceo()
    found = WorkAcceptance.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    contract, project, stage = _contract(data["contract_id"], data.get("stage_id"))
    found = WorkAcceptance.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    amount = _amount(data["amount"])
    accepted_on = _date(data.get("accepted_on"), "accepted_on")
    pos = selectors.contract_position(contract.pk)
    if pos.accepted + amount > project_services.effective_contract_amount(contract):
        raise err("exceeds_contract_amount", "Принятые работы превышают стоимость договора; нужно допсоглашение")
    company_id, uid, currency = current_company_id(), current_user_id(), contract.currency_id
    base = _to_base(amount, _rate(currency, accepted_on, data.get("fx_rate")))
    analytics = {"counterparty_id": project.customer_id, "project_id": project.pk}
    number = next_number("work_acceptance")
    acceptance_id = WorkAcceptance(company_id=company_id).pk  # идентификатор нужен проводкам как source_id
    entry = ledger.post_entry(
        company_id=company_id, actor_id=uid, operation_type="REVENUE_ACCEPT",
        entry_date=ledger_selectors.posting_date_for(company_id, accepted_on), fact_date=accepted_on,
        idempotency_key=f"acceptance:{idempotency_key}", description=f"Приёмка работ №{number}", approved_by_id=uid,
        source_type=SOURCE_ACCEPTANCE, source_id=acceptance_id,
        lines=[Line("1200", "DEBIT", amount, currency, amount_base=base, **analytics),
               Line("4010", "CREDIT", amount, currency, amount_base=base, **analytics)])
    offset = min(max(pos.advance_balance, ZERO), amount)
    offset_entry, adv_base, rec_base = None, ZERO, ZERO
    if offset > 0:
        adv_base = _share(pos.advance_base, offset, pos.advance_balance)
        rec_base = _share(base, offset, amount)
        lines = [Line("2020", "DEBIT", offset, currency, amount_base=adv_base, **analytics),
                 Line("1200", "CREDIT", offset, currency, amount_base=rec_base, **analytics)]
        diff = rec_base - adv_base  # аванс получен по иному курсу, чем приняты работы
        if diff > 0:
            lines.append(Line("6050", "DEBIT", diff, **analytics))
        elif diff < 0:
            lines.append(Line("4030", "CREDIT", -diff, **analytics))
        offset_entry = ledger.post_entry(
            company_id=company_id, actor_id=uid, operation_type="ADVANCE_OFFSET", entry_date=entry.entry_date,
            fact_date=accepted_on, idempotency_key=f"acceptance:{idempotency_key}:offset",
            description=f"Зачёт аванса, приёмка №{number}", lines=lines, approved_by_id=uid,
            source_type=SOURCE_ACCEPTANCE, source_id=acceptance_id)
    row = WorkAcceptance.objects.create(
        pk=acceptance_id, number=number, customer_id=project.customer_id, project=project, contract=contract,
        stage=stage,         amount=amount, currency=currency, amount_base=base, accepted_on=accepted_on,
        document_id=data.get("document_id"), comment=data.get("comment", ""), entry=entry, offset_entry=offset_entry,
        offset_amount=offset, offset_advance_base=adv_base, offset_receivable_base=rec_base, created_by_id=uid,
        idempotency_key=idempotency_key)
    audit.record("receivables.work_accepted", object_type="work_acceptance", object_id=row.pk,
                 data={"number": number, "offset": str(offset)})
    return row, True


@transaction.atomic
def refund_customer(data: dict, idempotency_key: str):
    """Возврат аванса заказчику: Дт 2020 / Кт деньги, не больше сальдо аванса по договору."""
    _require_ceo()
    found = CustomerRefund.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    contract, project, _ = _contract(data["contract_id"])
    found = CustomerRefund.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    amount = _amount(data["amount"])
    if not (data.get("reason") or "").strip():
        raise err("reason_required", "Укажите причину возврата")
    refunded_on = _date(data.get("refunded_on"), "refunded_on")
    company_id, uid, currency = current_company_id(), current_user_id(), contract.currency_id
    pos = selectors.contract_position(contract.pk)
    if amount > pos.advance_balance:
        raise err("refund_exceeds_advance", "Возврат больше остатка аванса по договору")
    try:
        account = treasury_selectors.get_account(company_id, uid, data["money_account_id"])
    except DomainError as exc:
        raise err("unknown_account", "Счёт не найден") from exc
    if account.kind not in METHOD or account.currency != currency:
        raise err("invalid_account", "Возврат выполняется со счёта директора или банковского счёта в валюте договора")
    # Возвращаемая часть аванса списывается по стоимости, по которой аванс получен (доля сальдо 2020 в TJS);
    # разницу с балансовой стоимостью валюты на счёте казначейство проводит как реализованную курсовую.
    base = amount if currency == BASE else _share(pos.advance_base, amount, pos.advance_balance)
    debit = Line("2020", "DEBIT", amount, currency, counterparty_id=project.customer_id, project_id=project.pk,
                 **({} if currency == BASE else {"amount_base": base}))
    refund_id = CustomerRefund(company_id=company_id).pk
    entry = treasury.pay_out_from_account(
        company_id=company_id, actor_id=uid, money_account_id=account.pk, amount=amount, debit_line=debit,
        operation_type="CUST_REFUND_ADV", entry_date=refunded_on,
        idempotency_key=f"customer-refund:{idempotency_key}", description="Возврат аванса заказчику",
        approved_by_id=uid, source_type=SOURCE_REFUND, source_id=refund_id)
    row = CustomerRefund.objects.create(
        pk=refund_id,
        customer_id=project.customer_id, project=project, contract=contract, amount=amount, currency=currency,
        amount_base=base, money_account_id=account.pk, refunded_on=refunded_on, entry=entry,
        comment=data["reason"].strip(), created_by_id=uid, idempotency_key=idempotency_key)
    audit.record("receivables.customer_refund", object_type="customer_refund", object_id=row.pk,
                 data={"reason": row.comment})
    return row, True

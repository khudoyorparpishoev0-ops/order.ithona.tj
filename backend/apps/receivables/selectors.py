"""Расчёты по договорам с заказчиками. Только CEO (проверяют сервисы и API; в БД — политика RLS)."""
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from apps.projects import services as project_services

from .models import AllocationTarget, CustomerReceipt, CustomerRefund, ReceiptAllocation, WorkAcceptance

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ContractPosition:
    advances_received: Decimal
    accepted: Decimal
    offset: Decimal
    paid_for_work: Decimal
    refunded: Decimal
    advance_balance: Decimal       # сальдо 2020 по договору
    receivable: Decimal            # сальдо 1200 по договору (к оплате заказчиком)
    advance_base: Decimal
    receivable_base: Decimal


def _agg(qs, *fields):
    row = qs.aggregate(**{f: Sum(f) for f in fields})
    return [row[f] or ZERO for f in fields]


def contract_position(contract_id) -> ContractPosition:
    allocs = ReceiptAllocation.unscoped.filter(contract_id=contract_id)
    adv, adv_base = _agg(allocs.filter(target=AllocationTarget.ADVANCE), "amount", "amount_base")
    paid, paid_base = _agg(allocs.filter(target=AllocationTarget.RECEIVABLE), "amount", "amount_base")
    accepted, accepted_base, offset, off_adv_base, off_rec_base = _agg(
        WorkAcceptance.unscoped.filter(contract_id=contract_id),
        "amount", "amount_base", "offset_amount", "offset_advance_base", "offset_receivable_base")
    refunded, refunded_base = _agg(CustomerRefund.unscoped.filter(contract_id=contract_id), "amount", "amount_base")
    return ContractPosition(
        advances_received=adv, accepted=accepted, offset=offset, paid_for_work=paid, refunded=refunded,
        advance_balance=adv - offset - refunded, receivable=accepted - offset - paid,
        advance_base=adv_base - off_adv_base - refunded_base, receivable_base=accepted_base - off_rec_base - paid_base)


def contract_has_operations(contract_id) -> bool:
    return (CustomerReceipt.unscoped.filter(contract_id=contract_id).exists()
            or ReceiptAllocation.unscoped.filter(contract_id=contract_id).exists()
            or WorkAcceptance.unscoped.filter(contract_id=contract_id).exists())


def acceptance_due_date(acceptance, contract):
    """Срок оплаты принятых работ по условиям этапа договора; None — срок договором не определён."""
    import datetime as dt

    stage = acceptance.stage
    if stage is None:
        return None
    if stage.due_condition == "FIXED_DATE":
        return stage.due_date
    if stage.due_days is None:
        return None
    if stage.due_condition == "AFTER_ACCEPTANCE":
        return acceptance.accepted_on + dt.timedelta(days=stage.due_days)
    if stage.due_condition == "AFTER_SIGNING" and contract.signed_on:
        return contract.signed_on + dt.timedelta(days=stage.due_days)
    return None


def overdue_position(contract, today=None) -> dict:
    """Просрочка — только по принятым и не оплаченным работам, срок оплаты которых по этапу договора истёк
    (ТЗ п. 19: неоплаченная стоимость договора и непринятые работы просрочкой не считаются).
    Зачёты аванса и оплаты гасят приёмки в порядке наступления сроков; приёмки без срока — последними."""
    from apps.core.timeutils import business_today

    today = today or business_today()
    pos = contract_position(contract.pk)
    settled = pos.offset + pos.paid_for_work
    rows = [(acceptance_due_date(a, contract), a.amount)
            for a in WorkAcceptance.unscoped.filter(contract_id=contract.pk).select_related("stage")]
    rows.sort(key=lambda r: (r[0] is None, r[0] or today))
    overdue = undefined = not_due = ZERO
    oldest = None
    for due, amount in rows:
        covered = min(settled, amount)
        settled -= covered
        open_part = amount - covered
        if open_part <= 0:
            continue
        if due is None:
            undefined += open_part
        elif due < today:
            overdue += open_part
            oldest = oldest or due
        else:
            not_due += open_part
    return {"overdue": overdue, "receivable_not_due": not_due, "receivable_due_date_undefined": undefined,
            "oldest_overdue_due_date": oldest, "days_overdue": (today - oldest).days if oldest else 0}


def receivables_report(contracts) -> list[dict]:
    """По договорам: стоимость, авансы, принято, зачтено, к оплате, остаток договора.
    «К оплате» — только по принятым работам: неоплаченная стоимость договора долгом не считается (ТЗ п. 19)."""
    rows = []
    for contract in contracts:
        pos = contract_position(contract.pk)
        total = project_services.effective_contract_amount(contract)
        rows.append({
            "contract_id": str(contract.pk), "project_id": str(contract.project_id), "number": contract.number,
            "currency": contract.currency_id, "contract_amount": total, "advances_received": pos.advances_received,
            "accepted": pos.accepted, "advance_offset": pos.offset, "paid_for_accepted_work": pos.paid_for_work,
            "advance_balance": pos.advance_balance, "receivable": pos.receivable,
            "remaining_contract_value": total - pos.accepted,
            **overdue_position(contract),
        })
    return rows


GUARDED_SOURCES = ("customer_receipt", "work_acceptance", "customer_refund")


def reversal_guard(entry):
    """Строгий вариант: проводки расчётов с заказчиком отдельно не сторнируются, пока нет обработчика,
    пересчитывающего поступление и приёмку в той же транзакции, — иначе карточка договора разойдётся с книгой."""
    if (entry.source_type or "") in GUARDED_SOURCES:  # все проводки модуля несут source_type
        return ("Проводки расчётов с заказчиком (поступление, приёмка работ, зачёт и возврат аванса) "
                "корректировкой пока не сторнируются")
    return None


def open_acceptances(contract) -> list[dict]:
    """Принятые работы договора с неоплаченной частью (зачёты и оплаты гасят приёмки по срокам, как в просрочке)."""
    from apps.core.timeutils import business_today

    today = business_today()
    pos = contract_position(contract.pk)
    settled = pos.offset + pos.paid_for_work
    rows = sorted(WorkAcceptance.unscoped.filter(contract_id=contract.pk).select_related("stage"),
                  key=lambda a: (acceptance_due_date(a, contract) is None, acceptance_due_date(a, contract) or today,
                                 a.number))
    out = []
    for a in rows:
        covered = min(settled, a.amount)
        settled -= covered
        if a.amount - covered > 0:
            due = acceptance_due_date(a, contract)
            out.append({"work_acceptance_id": str(a.pk), "number": a.number, "accepted_on": a.accepted_on,
                        "amount": a.amount, "open_amount": a.amount - covered, "due_date": due,
                        "is_overdue": bool(due and due < today)})
    return out


def customer_allocation_summary(customer_id, currency) -> dict:
    """Сводка для решения CEO о распределении поступления (№82): долг и авансы по каждому договору заказчика."""
    from apps.projects import selectors as project_selectors

    contracts = []
    total_receivable = total_advance = ZERO
    for c in project_selectors.customer_contracts(customer_id, currency):
        pos = contract_position(c.pk)
        total_receivable += max(pos.receivable, ZERO)
        total_advance += max(pos.advance_balance, ZERO)
        contracts.append({
            "contract_id": str(c.pk), "number": c.number, "project_id": str(c.project_id),
            "project_name": c.project.name, "currency": c.currency_id,
            "contract_amount": project_services.effective_contract_amount(c),
            "receivable": pos.receivable, "advance_balance": pos.advance_balance,
            "open_acceptances": open_acceptances(c) if pos.receivable > 0 else [],
        })
    return {"customer_id": str(customer_id), "currency": currency, "total_receivable": total_receivable,
            "total_advance_balance": total_advance, "allocation_required": total_receivable > 0,
            "contracts": contracts}

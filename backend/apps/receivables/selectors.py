"""Расчёты по договорам с заказчиками. Только CEO (проверяют сервисы и API; в БД — политика RLS)."""
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from apps.projects import services as project_services

from .models import CustomerReceipt, CustomerRefund, WorkAcceptance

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
    adv, adv_base, paid, paid_base = _agg(CustomerReceipt.unscoped.filter(contract_id=contract_id),
                                          "advance_part", "advance_base", "receivable_part", "receivable_base")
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
            or WorkAcceptance.unscoped.filter(contract_id=contract_id).exists())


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
        })
    return rows

"""Точки расширения казначейства для модулей-потребителей (accountable, requests).

Слушатель передачи вызывается в транзакции команды сразу после смены состояния передачи. Он получает
`TransferInfo` — состояние без счетов и участников, поэтому не раскрывает конфиденциальные счета и
одинаков для любой роли. Исключение слушателя откатывает команду.
"""
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

SENT, RECEIVED, DISCREPANCY, CANCELLED, RESOLVED = "SENT", "RECEIVED", "DISCREPANCY", "CANCELLED", "RESOLVED"
EVENTS = (SENT, RECEIVED, DISCREPANCY, CANCELLED, RESOLVED)


@dataclass(frozen=True)
class TransferInfo:
    id: UUID
    company_id: UUID
    number: int
    kind: str
    status: str
    currency: str
    amount: Decimal
    received_amount: Decimal | None
    payment_request_id: UUID | None
    sent_at: dt.datetime | None
    confirmed_at: dt.datetime | None
    discrepancy_resolution: str
    resolved_at: dt.datetime | None


def transfer_info(t) -> TransferInfo:
    return TransferInfo(
        id=t.pk, company_id=t.company_id, number=t.number, kind=t.kind, status=t.status, currency=t.currency,
        amount=t.amount, received_amount=t.received_amount, payment_request_id=t.payment_request_id,
        sent_at=t.sent_at, confirmed_at=t.confirmed_at, discrepancy_resolution=t.discrepancy_resolution,
        resolved_at=t.resolved_at,
    )


_transfer_listeners = []


def register_transfer_listener(fn):
    """fn(event: str, info: TransferInfo) -> None; event — одно из EVENTS."""
    if fn not in _transfer_listeners:
        _transfer_listeners.append(fn)


def unregister_transfer_listener(fn):
    if fn in _transfer_listeners:
        _transfer_listeners.remove(fn)


def notify_transfer(event: str, transfer) -> None:
    if not _transfer_listeners:
        return
    info = transfer_info(transfer)
    for fn in list(_transfer_listeners):
        fn(event, info)

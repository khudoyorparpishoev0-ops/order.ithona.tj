"""Помощник тестов других модулей: утверждённая корректировка, на которую может сослаться проводка."""
import uuid

from .models import AdjustmentRequest


def approved_adjustment(company, ceo, target_type="journal_entry", target_id=None) -> uuid.UUID:
    adj = AdjustmentRequest.unscoped.create(
        company_id=company.pk, number=int(uuid.uuid4().int % 10**12), target_type=target_type,
        target_id=target_id or uuid.uuid4(), kind="REVERSAL", status="APPROVED", reason="Тестовая корректировка",
        requested_by_id=ceo.pk, decided_by_id=ceo.pk, idempotency_key=f"test-{uuid.uuid4()}")
    return adj.pk

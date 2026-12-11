"""Чтение корректировок. CEO видит все; автор — свои неконфиденциальные; остальным раздел не существует."""
from .exceptions import NotFound
from .models import AdjustmentRequest, AdjustmentStatus
from .policies import can_request, is_ceo


def visible_adjustments(company_id, user_id):
    qs = AdjustmentRequest.unscoped.filter(company_id=company_id)
    if is_ceo():
        return qs
    if not can_request():
        return qs.none()
    return qs.filter(requested_by_id=user_id, is_confidential=False)


def get_adjustment(company_id, user_id, adjustment_id) -> AdjustmentRequest:
    adj = visible_adjustments(company_id, user_id).filter(pk=adjustment_id).first()
    if adj is None:
        raise NotFound("Корректировка не найдена")
    return adj


def pending_count(company_id) -> int:
    return AdjustmentRequest.unscoped.filter(
        company_id=company_id, status__in=[AdjustmentStatus.REQUESTED, AdjustmentStatus.APPROVED]).count()


def is_resolved(company_id, target_type, target_id) -> bool:
    """По объекту есть проведённая корректировка (например, расхождение сверки урегулировано)."""
    return AdjustmentRequest.unscoped.filter(company_id=company_id, target_type=target_type, target_id=target_id,
                                             status=AdjustmentStatus.POSTED).exists()

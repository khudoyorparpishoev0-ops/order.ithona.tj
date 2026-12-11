from rest_framework import serializers

from apps.adjustments import services
from apps.adjustments.models import TargetType


class AdjustmentCreate(serializers.Serializer):
    target_type = serializers.ChoiceField(choices=TargetType.values)
    target_id = serializers.UUIDField()
    reason = serializers.CharField()
    corrected_data = serializers.JSONField(required=False, default=dict)


class ApproveIn(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    resolution = serializers.ChoiceField(choices=["RETURN", "LOSS"], required=False, allow_null=True, default=None)


class RejectIn(serializers.Serializer):
    reason = serializers.CharField()


def adjustment_out(a, detail=False) -> dict:
    data = {
        "id": str(a.pk), "number": a.number, "target_type": a.target_type, "target_id": str(a.target_id),
        "kind": a.kind, "status": a.status, "reason": a.reason, "requested_by": str(a.requested_by_id),
        "requested_at": a.requested_at, "decided_by": a.decided_by_id and str(a.decided_by_id),
        "decided_at": a.decided_at, "decision_comment": a.decision_comment, "self_approved": a.self_approved,
        "posted_at": a.posted_at,
    }
    if detail:
        data.update(original_data=a.original_data, corrected_data=a.corrected_data, preview=services.preview(a),
                    reversal_entry_id=a.reversal_entry_id and str(a.reversal_entry_id),
                    result_entry_id=a.result_entry_id and str(a.result_entry_id))
    return data

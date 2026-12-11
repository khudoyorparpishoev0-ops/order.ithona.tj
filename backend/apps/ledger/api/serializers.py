from rest_framework import serializers

from apps.ledger.models import PeriodType


class PeriodIn(serializers.Serializer):
    type = serializers.ChoiceField(choices=[PeriodType.MONTH, PeriodType.YEAR])
    start = serializers.DateField()


class ReopenIn(serializers.Serializer):
    reason = serializers.CharField()


def period_out(p) -> dict:
    return {"id": str(p.pk), "type": p.period_type, "start": p.start_date, "end": p.end_date, "status": p.status,
            "money_account_id": p.money_account_id and str(p.money_account_id),
            "closed_by": p.closed_by_id and str(p.closed_by_id), "closed_at": p.closed_at,
            "reopened_by": p.reopened_by_id and str(p.reopened_by_id), "reopened_at": p.reopened_at,
            "reopen_reason": p.reopen_reason}

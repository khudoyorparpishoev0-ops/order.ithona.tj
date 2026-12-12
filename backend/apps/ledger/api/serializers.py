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


MONEY = {"max_digits": 20, "decimal_places": 2}
ANALYTICS = ("money_account_id", "employee_id", "counterparty_id", "project_id", "expense_category_id",
             "payment_request_id", "loan_id")


class LineIn(serializers.Serializer):
    account = serializers.CharField(max_length=8)
    side = serializers.ChoiceField(choices=["DEBIT", "CREDIT"])
    amount = serializers.DecimalField(**MONEY)
    currency = serializers.CharField(min_length=3, max_length=3, required=False, default="TJS")
    amount_base = serializers.DecimalField(**MONEY, required=False, allow_null=True)
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False, allow_null=True)
    budget_item = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    money_account_id = serializers.UUIDField(required=False, allow_null=True)
    employee_id = serializers.UUIDField(required=False, allow_null=True)
    counterparty_id = serializers.UUIDField(required=False, allow_null=True)
    project_id = serializers.UUIDField(required=False, allow_null=True)
    expense_category_id = serializers.UUIDField(required=False, allow_null=True)
    payment_request_id = serializers.UUIDField(required=False, allow_null=True)
    loan_id = serializers.UUIDField(required=False, allow_null=True)


class HistoryEntryIn(serializers.Serializer):
    key = serializers.CharField(max_length=100)
    operation_type = serializers.CharField(max_length=40, required=False, default="HISTORY_RECONCILIATION")
    entry_date = serializers.DateField()
    fact_date = serializers.DateField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    doc_confirmation = serializers.ChoiceField(choices=["CONFIRMED", "UNCONFIRMED"], required=False,
                                               default="UNCONFIRMED")
    lines = LineIn(many=True, min_length=2)


class ExpectedBalanceIn(serializers.Serializer):
    account = serializers.CharField(max_length=8)
    currency = serializers.CharField(min_length=3, max_length=3, required=False, default="TJS")
    amount = serializers.DecimalField(**MONEY)


class SwitchOpeningSourceIn(serializers.Serializer):
    import_batch_id = serializers.UUIDField()
    reason = serializers.CharField()
    backup_reference = serializers.CharField(max_length=128)
    historical_entries = HistoryEntryIn(many=True, min_length=1)
    reconciliation_entries = HistoryEntryIn(many=True, required=False, default=list)
    expected_balances = ExpectedBalanceIn(many=True, required=False, allow_null=True, default=None)


class ReconciliationApproveIn(serializers.Serializer):
    reason = serializers.CharField()
    items = LineIn(many=True, min_length=1)


def to_line(d):
    from apps.ledger.services import Line

    return Line(**{k: v for k, v in d.items() if v not in (None, "")})


def to_entry(d) -> dict:
    return {**d, "lines": [to_line(ln) for ln in d["lines"]]}


def entry_out(e) -> dict:
    return {"id": str(e.pk), "number": e.number, "date": e.entry_date, "operation_type": e.operation_type,
            "status": e.status}


class HistoryActualIn(serializers.Serializer):
    account = serializers.CharField(max_length=8)
    currency = serializers.CharField(min_length=3, max_length=3, required=False, default="TJS")
    amount = serializers.DecimalField(**MONEY)
    money_account_id = serializers.UUIDField(required=False, allow_null=True)
    counterparty_id = serializers.UUIDField(required=False, allow_null=True)
    employee_id = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, default="")


class HistoryActualsIn(serializers.Serializer):
    items = HistoryActualIn(many=True, min_length=1)

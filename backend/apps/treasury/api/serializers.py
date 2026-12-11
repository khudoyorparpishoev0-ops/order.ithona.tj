"""Входные схемы и представления казначейства. Поля ответа фильтруются по роли."""
from rest_framework import serializers

from apps.core.context import current_role
from apps.treasury import selectors
from apps.treasury.models import AccountKind

MONEY = {"max_digits": 20, "decimal_places": 2}


class MoneyAccountCreate(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[k for k in AccountKind.values if k != "TRANSIT"])
    name = serializers.CharField(max_length=255)
    currency = serializers.CharField(min_length=3, max_length=3)
    responsible_user_id = serializers.UUIDField(required=False, allow_null=True)
    employee_id = serializers.UUIDField(required=False, allow_null=True)


class MoneyAccountPatch(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    responsible_user_id = serializers.UUIDField(required=False)


class ExplainIn(serializers.Serializer):
    explanation = serializers.CharField()


class OpeningBalanceIn(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    date = serializers.DateField()
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False, allow_null=True)


class TransferCreate(serializers.Serializer):
    from_money_account_id = serializers.UUIDField()
    to_money_account_id = serializers.UUIDField(required=False, allow_null=True)
    to_ceo = serializers.BooleanField(required=False, default=False)
    amount = serializers.DecimalField(**MONEY)
    purpose = serializers.CharField(max_length=500)
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    payment_request_id = serializers.UUIDField(required=False, allow_null=True)
    kind = serializers.ChoiceField(choices=["REGULAR", "ADVANCE_ISSUE", "ADVANCE_RETURN"], required=False,
                                   default="REGULAR")


class InstantTransferIn(serializers.Serializer):
    from_money_account_id = serializers.UUIDField()
    to_money_account_id = serializers.UUIDField()
    amount = serializers.DecimalField(**MONEY)
    purpose = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ConfirmIn(serializers.Serializer):
    received_amount = serializers.DecimalField(**MONEY, required=False, allow_null=True)
    to_money_account_id = serializers.UUIDField(required=False, allow_null=True)


class DiscrepancyIn(serializers.Serializer):
    received_amount = serializers.DecimalField(**MONEY)
    to_money_account_id = serializers.UUIDField(required=False, allow_null=True)


class ResolveIn(serializers.Serializer):
    resolution = serializers.ChoiceField(choices=["RETURN", "LOSS"])
    adjustment_id = serializers.UUIDField()
    reason = serializers.CharField()


class ReconciliationIn(serializers.Serializer):
    money_account_id = serializers.UUIDField()
    date = serializers.DateField()
    actual_balance = serializers.DecimalField(**MONEY)
    explanation = serializers.CharField(required=False, allow_blank=True, default="")


class FxIn(serializers.Serializer):
    from_money_account_id = serializers.UUIDField()
    to_money_account_id = serializers.UUIDField()
    from_amount = serializers.DecimalField(**MONEY)
    to_amount = serializers.DecimalField(**MONEY)
    fee_amount = serializers.DecimalField(**MONEY, required=False, default=0)
    fee_currency = serializers.CharField(min_length=3, max_length=3, required=False, allow_null=True)
    executed_at = serializers.DateField(required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


def account_out(acc) -> dict:
    data = {
        "id": str(acc.pk), "name": acc.name, "kind": acc.kind, "currency": acc.currency,
        "responsible_user_id": acc.responsible_user_id and str(acc.responsible_user_id),
        "employee_id": acc.employee_id and str(acc.employee_id), "is_active": acc.is_active,
        "last_reconciled_at": acc.last_reconciled_at,
    }
    if current_role() == "CEO":
        data["is_confidential"] = acc.is_confidential
    if selectors.shows_balance(acc):
        data["balance"] = acc.balance_row.balance
    return data


def operation_out(line) -> dict:
    return {"entry_id": str(line.entry_id), "number": line.entry.number, "date": line.entry_date,
            "operation_type": line.entry.operation_type, "side": line.side, "amount": line.amount,
            "currency": line.currency, "description": line.entry.description, "status": line.entry.status}


def transfer_out(t) -> dict:
    return {
        "id": str(t.pk), "number": t.number, "kind": t.kind, "status": t.status,
        "from": selectors.transfer_party(t, "from"), "to": selectors.transfer_party(t, "to"),
        "currency": t.currency, "amount": t.amount, "received_amount": t.received_amount, "purpose": t.purpose,
        "comment": t.comment, "sender_id": str(t.sender_id), "receiver_id": str(t.receiver_id),
        "payment_request_id": t.payment_request_id and str(t.payment_request_id), "created_at": t.created_at,
        "sent_at": t.sent_at, "confirmed_at": t.confirmed_at, "discrepancy_resolution": t.discrepancy_resolution,
    }


RECON_FIELDS = ("opening", "received", "issued", "paid", "returned", "fx_in", "fx_out", "other_in", "other_out",
                "calculated", "actual", "difference")


def reconciliation_out(r) -> dict:
    return {"id": str(r.pk), "money_account_id": str(r.money_account_id), "date": r.day, "status": r.status,
            "explanation": r.explanation, "confirmed_by": str(r.confirmed_by_id), "created_at": r.created_at,
            "notes": [{"text": n.text, "author_id": str(n.author_id), "created_at": n.created_at}
                      for n in r.notes.all()],
            **{f: getattr(r, f) for f in RECON_FIELDS}}


def exchange_out(x) -> dict:
    return {"id": str(x.pk), "from_money_account_id": str(x.from_account_id),
            "to_money_account_id": str(x.to_account_id), "from_amount": x.amount_from, "to_amount": x.amount_to,
            "actual_rate": x.actual_rate, "realized_difference": x.realized_difference, "fee_amount": x.fee,
            "fee_currency": x.fee_currency, "executed_at": x.exchanged_at, "responsible_id": str(x.responsible_id),
            "comment": x.comment}


def reservation_out(r) -> dict:
    return {"id": str(r.pk), "payment_request_id": str(r.payment_request_id), "currency": r.currency,
            "initial_amount": r.initial_amount, "amount": r.amount, "funding_mode": r.funding_mode,
            "status": r.status, "created_at": r.created_at}


class FxRateIn(serializers.Serializer):
    currency = serializers.CharField(min_length=3, max_length=3)
    rate = serializers.DecimalField(max_digits=20, decimal_places=8)
    date = serializers.DateField()


class FxSyncIn(serializers.Serializer):
    date = serializers.DateField()


class RevaluationIn(serializers.Serializer):
    date = serializers.DateField()
    currencies = serializers.ListField(child=serializers.CharField(min_length=3, max_length=3), required=False)


def rate_out(r) -> dict:
    return {"id": str(r.pk), "currency": r.currency_id, "rate": r.rate, "date": r.rate_date, "source": r.source,
            "created_at": r.created_at}


def revaluation_out(r) -> dict:
    return {"id": str(r.pk), "date": r.as_of, "currency": r.currency, "rate": r.rate, "rate_source": r.rate_source,
            "rate_date": r.rate_date, "trigger": r.trigger, "gain_total": r.gain_total, "loss_total": r.loss_total,
            "items": r.items, "created_by": str(r.created_by_id), "created_at": r.created_at}


def revaluation_preview_out(p) -> dict:
    return {"account": p["account_code"], "currency": p["currency"], "amount": p["amount"],
            "base_before": p["base"], "base_after": p["base_after"], "delta": p["delta"], "rate": p["rate"],
            "rate_date": p["rate_date"], "rate_source": p["rate_source"],
            **{f: str(p[f]) for f in ("money_account_id", "employee_id", "counterparty_id", "project_id",
                                      "payment_request_id", "loan_id") if p[f]}}

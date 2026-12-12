from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.counterparties.api.common import get_or_404, idempotency_key, roles_or_404
from apps.projects.models import Contract
from apps.receivables import selectors, services
from apps.receivables.models import CustomerReceipt, WorkAcceptance

CEO_ONLY = [roles_or_404("CEO")]
MONEY = {"max_digits": 20, "decimal_places": 2}


def money(value):
    return None if value is None else f"{value:.2f}"


class AllocationIn(serializers.Serializer):
    target = serializers.ChoiceField(choices=["RECEIVABLE", "ADVANCE"])
    contract_id = serializers.UUIDField(required=False, allow_null=True)
    work_acceptance_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.DecimalField(**MONEY)


class ReceiptIn(serializers.Serializer):
    contract_id = serializers.UUIDField(required=False, allow_null=True)
    allocations = AllocationIn(many=True, required=False)
    stage_id = serializers.UUIDField(required=False, allow_null=True)
    kind = serializers.ChoiceField(choices=["ADVANCE", "PARTIAL", "STAGE", "FINAL"])
    amount = serializers.DecimalField(**MONEY)
    money_account_id = serializers.UUIDField()
    received_on = serializers.DateField(required=False)
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True)


class AcceptanceIn(serializers.Serializer):
    contract_id = serializers.UUIDField()
    stage_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.DecimalField(**MONEY)
    accepted_on = serializers.DateField(required=False)
    document_id = serializers.UUIDField(required=False, allow_null=True)
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True)


class RefundIn(serializers.Serializer):
    contract_id = serializers.UUIDField()
    amount = serializers.DecimalField(**MONEY)
    money_account_id = serializers.UUIDField()
    refunded_on = serializers.DateField(required=False)
    reason = serializers.CharField()


def _valid(cls, request):
    ser = cls(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def _common(row) -> dict:
    return {"id": str(row.pk), "customer_id": str(row.customer_id), "project_id": str(row.project_id),
            "contract_id": str(row.contract_id), "amount": money(row.amount), "currency": row.currency,
            "comment": row.comment, "created_at": row.created_at}


def receipt_out(r) -> dict:
    return {**_common(r), "number": r.number, "kind": r.kind, "method": r.method, "received_on": r.received_on,
            "stage_id": r.stage_id and str(r.stage_id), "money_account_id": str(r.money_account_id),
            "paid_for_accepted_work": money(r.receivable_part), "advance": money(r.advance_part),
            "allocations": [{"target": a.target, "contract_id": str(a.contract_id), "project_id": str(a.project_id),
                             "work_acceptance_id": a.work_acceptance_id and str(a.work_acceptance_id),
                             "amount": money(a.amount)} for a in r.allocations.order_by("target", "id")]}


def _summary_out(value):
    if isinstance(value, dict):
        return {k: _summary_out(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_summary_out(v) for v in value]
    return money(value) if hasattr(value, "quantize") else value


class AllocationSummaryView(APIView):
    """Сводка перед регистрацией поступления (№82): долг и авансы заказчика по договорам."""

    permission_classes = CEO_ONLY

    def get(self, request):
        from uuid import UUID

        try:
            customer_id = UUID(request.query_params.get("customer_id", ""))
        except ValueError:
            raise services.err("validation_error", "customer_id обязателен", status=400) from None
        currency = (request.query_params.get("currency") or "TJS").upper()
        if not currency.isalpha() or len(currency) != 3:
            raise services.err("validation_error", "Неверная валюта", status=400)
        return Response(_summary_out(services.allocation_summary(customer_id, currency)))


def acceptance_out(a) -> dict:
    return {**_common(a), "number": a.number, "accepted_on": a.accepted_on, "stage_id": a.stage_id and str(a.stage_id),
            "document_id": a.document_id and str(a.document_id), "advance_offset": money(a.offset_amount),
            "to_pay": money(a.amount - a.offset_amount), "journal_entry_id": str(a.entry_id)}


class ReceiptsView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request):
        return Response({"results": [receipt_out(r) for r in CustomerReceipt.objects.all()[:200]]})

    def post(self, request):
        key = idempotency_key(request)
        data = _valid(ReceiptIn, request)
        if data.get("allocations"):
            data["allocations"] = [{k: (str(v) if k.endswith("_id") and v else v) for k, v in a.items()}
                                   for a in data["allocations"]]
        if not data.get("contract_id") and not data.get("allocations"):
            raise services.err("validation_error", "Нужен contract_id или распределение", status=400)
        row, created = services.register_receipt(data, key)
        return Response(receipt_out(row), status=201 if created else 200)


class ReceiptDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(receipt_out(get_or_404(CustomerReceipt.objects, pk)))


class AcceptancesView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request):
        return Response({"results": [acceptance_out(a) for a in WorkAcceptance.objects.all()[:200]]})

    def post(self, request):
        key = idempotency_key(request)
        row, created = services.accept_work(_valid(AcceptanceIn, request), key)
        return Response(acceptance_out(row), status=201 if created else 200)


class AcceptanceDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(acceptance_out(get_or_404(WorkAcceptance.objects, pk)))


class CustomerRefundsView(APIView):
    permission_classes = CEO_ONLY

    def post(self, request):
        key = idempotency_key(request)
        row, created = services.refund_customer(_valid(RefundIn, request), key)
        return Response({**_common(row), "kind": "REFUND", "refunded_on": row.refunded_on},
                        status=201 if created else 200)


class ReceivablesView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request):
        contracts = Contract.objects.select_related("project").order_by("number")
        rows = selectors.receivables_report(contracts)
        if request.query_params.get("overdue") == "true":
            rows = [r for r in rows if r["overdue"] > 0]
        return Response({"results": [{k: (money(v) if hasattr(v, "quantize") else v) for k, v in r.items()}
                                     for r in rows]})

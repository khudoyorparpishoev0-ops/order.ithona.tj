from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_helpers import idempotency_key, roles_or_404
from apps.director import selectors, services

MONEY = {"max_digits": 20, "decimal_places": 2}
CEO = [roles_or_404("CEO")]


class OperationIn(serializers.Serializer):
    money_account_id = serializers.UUIDField()
    amount = serializers.DecimalField(**MONEY)
    operation_date = serializers.DateField(required=False)
    basis = serializers.CharField(max_length=1000)


class SalaryAccrualIn(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    period = serializers.DateField()
    operation_date = serializers.DateField(required=False)
    basis = serializers.CharField(max_length=1000)


class SalaryOffsetIn(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    operation_date = serializers.DateField(required=False)
    basis = serializers.CharField(max_length=1000)


class CompanyExpenseIn(SalaryOffsetIn):
    supplier_id = serializers.UUIDField()
    payment_request_id = serializers.UUIDField(required=False)


class PeriodIn(serializers.Serializer):
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)


def entry_out(e):
    return {"id": str(e.pk), "number": f"{e.fiscal_year}/{e.number}", "entry_date": e.entry_date.isoformat(),
            "operation_type": e.operation_type, "description": e.description, "status": e.status}


class SummaryView(APIView):
    permission_classes = CEO

    def get(self, request):
        return Response({k: f"{v:.2f}" for k, v in selectors.summary().items()} | {"currency": "TJS"})


class OperationsView(APIView):
    permission_classes = CEO

    def get(self, request):
        ser = PeriodIn(data=request.query_params)
        ser.is_valid(raise_exception=True)
        return Response({"results": [entry_out(e) for e in selectors.operations(**ser.validated_data)[:500]]})


class CommandView(APIView):
    permission_classes = CEO
    kind = ""

    def post(self, request):
        ser = OperationIn(data=request.data)
        ser.is_valid(raise_exception=True)
        entry = services.register(self.kind, ser.validated_data, idempotency_key(request))
        return Response(entry_out(entry), status=201)


class ServiceCommandView(APIView):
    """Команды с собственным сервисом и телом (зарплата директора, оплата за компанию)."""
    permission_classes = CEO
    serializer = OperationIn
    service = None

    def post(self, request):
        ser = self.serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        entry = self.service(ser.validated_data, idempotency_key(request))
        return Response(entry_out(entry), status=201)

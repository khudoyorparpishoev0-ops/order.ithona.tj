from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accountable import selectors, services
from apps.counterparties.api.common import ALL_ROLES, idempotency_key, method_roles, roles_or_404


def money(value):
    return None if value is None else f"{value:.2f}"


class IssueIn(serializers.Serializer):
    payment_request_id = serializers.UUIDField()
    from_account_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    purpose = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    report_due_date = serializers.DateField(required=False, allow_null=True, default=None)


class ReturnIn(serializers.Serializer):
    payment_request_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    to_account_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class ConfirmIn(serializers.Serializer):
    received_amount = serializers.DecimalField(max_digits=20, decimal_places=2, required=False, allow_null=True,
                                               default=None)


def _valid(cls, request):
    ser = cls(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def issue_out(row) -> dict:
    return {"id": str(row.pk), "payment_request_id": str(row.request_id), "employee_id": str(row.employee_id),
            "amount": money(row.amount), "received_amount": money(row.received_amount), "currency": row.currency,
            "status": row.status, "purpose": row.purpose, "report_due_date": row.report_due_on,
            "issued_by": str(row.issued_by_id), "created_at": row.created_at}


def return_out(row) -> dict:
    return {"id": str(row.pk), "payment_request_id": str(row.request_id), "employee_id": str(row.employee_id),
            "amount": money(row.amount), "received_amount": money(row.received_amount), "currency": row.currency,
            "status": row.status, "created_at": row.created_at}


def card_out(rows) -> list:
    return [{k: (money(v) if k != "currency" else v) for k, v in row.items()} for row in rows]


class IssuesView(APIView):
    permission_classes = [method_roles({"GET": ALL_ROLES, "POST": ("CEO", "CASHIER")})]

    def get(self, request):
        return Response({"results": [issue_out(r) for r in selectors.visible_issues()[:200]]})

    def post(self, request):
        key = idempotency_key(request)
        data = _valid(IssueIn, request)
        row = services.issue(data["payment_request_id"], from_account_id=data["from_account_id"],
                             amount=data["amount"], idempotency_key=key, purpose=data["purpose"],
                             report_due_on=data["report_due_date"])
        return Response(issue_out(row), status=201)


class IssueCommandView(APIView):
    command = None
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def post(self, request, pk):
        key = idempotency_key(request)
        if self.command == "send":
            row = services.send_issue(pk, key)
        elif self.command == "cancel":
            row = services.cancel_issue(pk)
        else:
            row = services.confirm_issue(pk, key, _valid(ConfirmIn, request)["received_amount"])
        return Response(issue_out(row))


class ReturnsView(APIView):
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request):
        return Response({"results": [return_out(r) for r in selectors.visible_returns()[:200]]})

    def post(self, request):
        key = idempotency_key(request)
        data = _valid(ReturnIn, request)
        row = services.return_funds(data["payment_request_id"], amount=data["amount"], idempotency_key=key,
                                    to_account_id=data["to_account_id"])
        return Response(return_out(row), status=201)


class ReturnConfirmView(APIView):
    permission_classes = [roles_or_404("CEO", "CASHIER")]

    def post(self, request, pk):
        key = idempotency_key(request)
        return Response(return_out(services.confirm_return(pk, key, _valid(ConfirmIn, request)["received_amount"])))


class BalancesView(APIView):
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request):
        rows = selectors.balances()
        return Response({"results": [{**r, "currencies": card_out(r["currencies"])} for r in rows]})


class EmployeeView(APIView):
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request, pk):
        if not selectors.can_see_employee(pk):
            raise NotFound()
        return Response({"employee_id": str(pk), "currencies": card_out(selectors.employee_card(pk))})

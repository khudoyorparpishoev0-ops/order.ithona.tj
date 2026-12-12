from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_helpers import get_or_404, idempotency_key, roles_or_404
from apps.loans import selectors, services

MONEY = {"max_digits": 20, "decimal_places": 2}
CEO = [roles_or_404("CEO")]


def money(value):
    return None if value is None else f"{value:.2f}"


def _valid(cls, request, **kw):
    ser = cls(data=request.data, **kw)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


class LoanIn(serializers.Serializer):
    lender = serializers.CharField(max_length=255)
    lender_kind = serializers.ChoiceField(choices=["BANK", "INDIVIDUAL", "COMPANY"])
    contract_number = serializers.CharField(max_length=64, required=False, allow_blank=True)
    principal = serializers.DecimalField(**MONEY)
    currency = serializers.CharField(max_length=3, required=False)
    interest_method = serializers.ChoiceField(choices=["NONE", "FIXED", "SIMPLE"], required=False)
    interest_rate = serializers.DecimalField(max_digits=9, decimal_places=4, required=False)
    fixed_interest = serializers.DecimalField(**MONEY, required=False)
    issued_at = serializers.DateField()
    due_date = serializers.DateField()
    comment = serializers.CharField(required=False, allow_blank=True)


class DrawdownIn(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    money_account_id = serializers.UUIDField()
    received_on = serializers.DateField(required=False)
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False)
    comment = serializers.CharField(required=False, allow_blank=True)


class AccrualIn(serializers.Serializer):
    accrue_to = serializers.DateField(required=False)
    amount = serializers.DecimalField(**MONEY, required=False)
    fx_rate = serializers.DecimalField(max_digits=20, decimal_places=8, required=False)
    comment = serializers.CharField(required=False, allow_blank=True)


class RepaymentIn(serializers.Serializer):
    principal_amount = serializers.DecimalField(**MONEY, required=False)
    interest_amount = serializers.DecimalField(**MONEY, required=False)
    money_account_id = serializers.UUIDField()
    paid_on = serializers.DateField(required=False)
    comment = serializers.CharField(required=False, allow_blank=True)


class ScheduleLineIn(serializers.Serializer):
    due_date = serializers.DateField()
    principal = serializers.DecimalField(**MONEY, required=False)
    interest = serializers.DecimalField(**MONEY, required=False)


class ScheduleIn(serializers.Serializer):
    lines = ScheduleLineIn(many=True)


def op_out(op) -> dict:
    return {"id": str(op.pk), "kind": op.kind, "amount": money(op.amount), "amount_base": money(op.amount_base),
            "date": op.op_date, "period_from": op.period_from,
            "money_account_id": op.money_account_id and str(op.money_account_id),
            "journal_entry_id": str(op.entry_id), "comment": op.comment}


def schedule_out(loan) -> list[dict]:
    return [{"id": str(r["id"]), "due_date": r["due_date"], "principal": money(r["principal"]),
             "interest": money(r["interest"]), "principal_paid": money(r["principal_paid"]),
             "interest_paid": money(r["interest_paid"]), "overdue": r["overdue"]}
            for r in selectors.schedule_state(loan)]


def loan_out(loan, full=False) -> dict:
    late = selectors.overdue(loan)
    out = {"id": str(loan.pk), "number": loan.number, "lender": loan.lender, "lender_kind": loan.lender_kind,
           "contract_number": loan.contract_number, "principal": money(loan.principal), "currency": loan.currency,
           "interest_method": loan.interest_method, "interest_rate": f"{loan.interest_rate:.4f}",
           "fixed_interest": money(loan.fixed_interest), "issued_at": loan.issued_at, "due_date": loan.due_date,
           "drawn_total": money(loan.drawn_total), "principal_repaid": money(loan.principal_repaid),
           "outstanding_principal": money(loan.outstanding_principal),
           "interest_accrued": money(loan.interest_accrued), "interest_paid": money(loan.interest_paid),
           "interest_due": money(loan.interest_due), "accrued_to": loan.accrued_to,
           "overdue_principal": money(late["principal"]), "overdue_interest": money(late["interest"]),
           "overdue_since": late["since"], "comment": loan.comment}
    if full:
        out["schedule"] = schedule_out(loan)
        out["operations"] = [op_out(op) for op in loan.operations.all()]
    return out


class LoansView(APIView):
    permission_classes = CEO

    def get(self, request):
        return Response({"results": [loan_out(x) for x in selectors.visible_loans()[:200]]})

    def post(self, request):
        loan, created = services.create_loan(_valid(LoanIn, request), idempotency_key(request))
        return Response(loan_out(loan, True), status=201 if created else 200)


class LoanDetailView(APIView):
    permission_classes = CEO

    def get(self, request, pk):
        return Response(loan_out(get_or_404(selectors.visible_loans(), pk), True))


class LoanScheduleView(APIView):
    permission_classes = CEO

    def get(self, request, pk):
        return Response({"results": schedule_out(get_or_404(selectors.visible_loans(), pk))})

    def put(self, request, pk):
        idempotency_key(request)
        loan = services.set_schedule(pk, _valid(ScheduleIn, request)["lines"])
        return Response({"results": schedule_out(loan)})


class LoanCommandView(APIView):
    permission_classes = CEO

    def post(self, request, pk, command):
        key = idempotency_key(request)
        if command == "drawdowns":
            loan, op, created = services.draw_down(pk, _valid(DrawdownIn, request), key)
            ops = [op]
        elif command == "interest-accruals":
            loan, op, created = services.accrue_interest(pk, _valid(AccrualIn, request), key)
            ops = [op]
        else:
            loan, ops, created = services.repay(pk, _valid(RepaymentIn, request), key)
        return Response({"loan": loan_out(loan), "operations": [op_out(o) for o in ops]},
                        status=201 if created else 200)


class InterestPreviewView(APIView):
    permission_classes = CEO

    def get(self, request, pk):
        loan = get_or_404(selectors.visible_loans(), pk)
        date_to = serializers.DateField().to_internal_value(request.query_params.get("accrue_to") or "")
        amount, start = selectors.suggested_interest(loan, date_to)
        return Response({"accrue_to": date_to, "period_from": start, "amount": money(amount)})

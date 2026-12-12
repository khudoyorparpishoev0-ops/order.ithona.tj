from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_helpers import get_or_404, idempotency_key, method_roles, roles_or_404
from apps.recurring import selectors, services

MONEY = {"max_digits": 20, "decimal_places": 2}
VIEWERS = ("CEO", "ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER")  # не-CEO — только где ответственный


def money(value):
    return None if value is None else f"{value:.2f}"


class ScheduleIn(serializers.Serializer):
    title = serializers.CharField(max_length=255)
    payee = serializers.CharField(max_length=255, required=False, allow_blank=True)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    expense_category_id = serializers.UUIDField()
    project_id = serializers.UUIDField(required=False, allow_null=True)
    budget_item = serializers.CharField(required=False, allow_blank=True)
    amount = serializers.DecimalField(**MONEY)
    approved_limit = serializers.DecimalField(**MONEY, required=False)
    currency = serializers.CharField(max_length=3, required=False)
    periodicity = serializers.ChoiceField(choices=["WEEKLY", "MONTHLY", "QUARTERLY", "YEARLY"])
    pay_day = serializers.IntegerField(min_value=1, max_value=31)
    responsible_id = serializers.UUIDField()
    required_doc_types = serializers.ListField(child=serializers.CharField(max_length=32), required=False)
    valid_from = serializers.DateField()
    valid_to = serializers.DateField(required=False, allow_null=True)


class CommentIn(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True)


class AmountIn(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    reason = serializers.CharField()


def _valid(cls, request, **kw):
    ser = cls(data=request.data, **kw)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def schedule_out(s) -> dict:
    return {"id": str(s.pk), "number": s.number, "title": s.title, "payee": s.payee,
            "supplier_id": s.supplier_id and str(s.supplier_id),
            "expense_category_id": str(s.expense_category_id), "project_id": s.project_id and str(s.project_id),
            "budget_item": s.budget_item, "amount": money(s.amount), "approved_limit": money(s.approved_limit),
            "currency": s.currency, "periodicity": s.periodicity, "pay_day": s.pay_day,
            "responsible_id": str(s.responsible_id), "required_doc_types": s.required_doc_types,
            "valid_from": s.valid_from, "valid_to": s.valid_to, "status": s.status,
            "status_comment": s.status_comment, "approved_at": s.approved_at,
            "approved_by": s.approved_by_id and str(s.approved_by_id)}


def occurrence_out(o) -> dict:
    req = o.payment_request
    return {"id": str(o.pk), "period_start": o.period_start, "due_date": o.due_date,
            "payment_request_id": str(req.pk), "request_number": req.number, "auto_approved": o.auto_approved,
            "note": o.note, "approval_status": req.approval_status, "payment_status": req.payment_status,
            "requested_amount": money(req.requested_amount), "approved_amount": money(req.approved_amount)}


class SchedulesView(APIView):
    permission_classes = [method_roles({"GET": VIEWERS, "POST": ("CEO",)})]

    def get(self, request):
        return Response({"results": [schedule_out(s) for s in selectors.visible_schedules()[:200]]})

    def post(self, request):
        s, created = services.create_schedule(_valid(ScheduleIn, request), idempotency_key(request))
        return Response(schedule_out(s), status=201 if created else 200)


class ScheduleDetailView(APIView):
    permission_classes = [method_roles({"GET": VIEWERS, "PATCH": ("CEO",)})]

    def get(self, request, pk):
        return Response(schedule_out(get_or_404(selectors.visible_schedules(), pk)))

    def patch(self, request, pk):
        return Response(schedule_out(services.update_schedule(pk, _valid(ScheduleIn, request, partial=True))))


class ScheduleActionView(APIView):
    permission_classes = [roles_or_404("CEO")]

    def post(self, request, pk, action):
        idempotency_key(request)
        if action == "approve":
            s = services.approve_schedule(pk)
        else:
            s = services.set_status(pk, action, _valid(CommentIn, request).get("comment", ""))
        return Response(schedule_out(s))


class OccurrencesView(APIView):
    permission_classes = [roles_or_404(*VIEWERS)]

    def get(self, request, pk):
        s = get_or_404(selectors.visible_schedules(), pk)
        return Response({"results": [occurrence_out(o) for o in selectors.occurrences(s)[:200]]})


class OccurrenceAmountView(APIView):
    permission_classes = [roles_or_404(*VIEWERS)]

    def post(self, request, pk):
        idempotency_key(request)
        data = _valid(AmountIn, request)
        occ, _, outcome = services.change_occurrence_amount(pk, amount=data["amount"], reason=data["reason"])
        occ.refresh_from_db()
        return Response({**occurrence_out(occ), "outcome": outcome})

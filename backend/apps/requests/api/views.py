from django.http import HttpResponse
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.counterparties.api.common import ALL_ROLES, idempotency_key, method_roles, roles_or_404
from apps.requests import selectors, services
from apps.requests.models import ExpenseRecognition

from . import print_form
from . import serializers as s

PAYERS = ("CEO", "CASHIER", "ACCOUNTANT")
CHECKERS = ("CEO", "ACCOUNTANT")


def _valid(cls, request, **kwargs):
    ser = cls(data=request.data, **kwargs)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def _get(pk):
    req = selectors.get_request(pk)
    if req is None:
        raise NotFound()
    return req


class RequestListView(APIView):
    # RBAC_MATRIX §3.3: создавать заявки кассиру не дано (D-19); главный инженер — пока без механизма
    # разрешения (D-20, ждёт директора).
    permission_classes = [method_roles({"GET": ALL_ROLES,
                                        "POST": ("CEO", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")})]

    def get(self, request):
        qs = selectors.visible_requests().order_by("-created_at")
        for field in ("approval_status", "payment_status", "document_status", "project_id"):
            if request.query_params.get(field):
                qs = qs.filter(**{field: request.query_params[field]})
        if request.query_params.get("awaiting") == "additional_approval":
            qs = qs.filter(additional_requested_amount__isnull=False)
        elif request.query_params.get("awaiting") == "verification":
            qs = qs.filter(verification_requested_at__isnull=False)
        if request.query_params.get("is_closed") in ("true", "false"):
            qs = qs.filter(is_closed=request.query_params["is_closed"] == "true")
        return Response({"results": [s.request_out(r) for r in qs[:200]]})

    def post(self, request):
        key = idempotency_key(request)
        req, created = services.create_request(_valid(s.RequestIn, request), key)
        return Response(s.request_out(req, detail=True), status=201 if created else 200)


class RequestDetailView(APIView):
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request, pk):
        return Response(s.request_out(_get(pk), detail=True))

    def patch(self, request, pk):
        _get(pk)
        req = services.update_request(pk, _valid(s.RequestIn, request, partial=True))
        return Response(s.request_out(req, detail=True))


class RequestCommandView(APIView):
    command = None
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def post(self, request, pk):
        _get(pk)
        idempotency_key(request)
        body, warnings = request.data, []
        if self.command == "submit":
            req = services.submit(pk)
        elif self.command == "withdraw":
            req = services.withdraw(pk)
        elif self.command == "return":
            req = services.return_for_rework(pk, body.get("comment", ""))
        elif self.command == "reject":
            req = services.reject(pk, body.get("reason", ""))
        elif self.command == "cancel":
            req = services.cancel(pk, body.get("reason", ""))
        elif self.command == "assign":
            req = services.assign(pk, _valid(s.AssignIn, request)["responsible_id"])
        elif self.command == "reopen":
            req, warnings = services.reopen(pk, _valid(s.ReasonIn, request)["reason"])
        elif self.command == "request-additional-approval":
            req = services.request_additional_approval(pk, **_valid(s.AdditionalRequestIn, request))
        elif self.command == "decline-additional":
            req = services.decline_additional(pk, _valid(s.ReasonIn, request)["reason"])
        elif self.command == "submit-for-verification":
            req = services.submit_for_verification(pk)
        elif self.command == "approve":
            req, warnings = services.approve(pk, **_valid(s.ApproveIn, request))
        elif self.command == "approve-additional":
            req, warnings = services.approve_additional(pk, **_valid(s.ApproveAdditionalIn, request))
        else:
            req = services.close(pk)
        return Response({**s.request_out(req, detail=True), "warnings": warnings})


class CloseCheckView(APIView):
    permission_classes = [roles_or_404(*CHECKERS)]

    def get(self, request, pk):
        return Response(services.close_check(pk))


class PrintView(APIView):
    """Печатная форма заявки (ТЗ п. 11). Права и состав полей — как у карточки: только то, что видит роль."""
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request, pk):
        html = print_form.render(s.request_out(_get(pk), detail=True))
        response = HttpResponse(html, content_type="text/html; charset=utf-8")
        response["Cache-Control"] = "no-store"
        response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
        return response


class PaymentsView(APIView):
    permission_classes = [method_roles({"GET": ALL_ROLES, "POST": PAYERS})]

    def get(self, request, pk):
        return Response({"results": [s.payment_out(p) for p in _get(pk).payments.all()]})

    def post(self, request, pk):
        key = idempotency_key(request)
        data = _valid(s.PaymentIn, request)
        payment, req, warnings = services.pay(
            pk, money_account_id=data["source_money_account_id"], amount=data["amount"], idempotency_key=key,
            paid_on=data.get("paid_on"), supplier_id=data.get("recipient_supplier_id"),
            performed_outside_platform=data["performed_outside_platform"], violation_reason=data["violation_reason"],
            confirm_not_duplicate=data["confirm_not_duplicate"], comment=data["comment"])
        return Response({"payment": s.payment_out(payment), "request": s.request_out(req), "warnings": warnings},
                        status=201)


class RefundsView(APIView):
    permission_classes = [method_roles({"GET": PAYERS, "POST": PAYERS})]

    def get(self, request, pk):
        return Response({"results": [s.refund_out(r) for r in _get(pk).refunds.all()]})

    def post(self, request, pk):
        key = idempotency_key(request)
        data = _valid(s.RefundIn, request)
        row, req = services.refund(pk, money_account_id=data["money_account_id"], amount=data["amount"],
                                   idempotency_key=key, received_on=data.get("received_on"), comment=data["comment"])
        return Response({"refund": s.refund_out(row), "request": s.request_out(req)}, status=201)


class DocumentsView(APIView):
    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request, pk):
        rows = _get(pk).allocations.select_related("document", "recognition")
        return Response({"results": [s.allocation_out(a) for a in rows]})

    def post(self, request, pk):
        key = idempotency_key(request)
        alloc, req = services.register_document(pk, _valid(s.DocumentIn, request), key)
        return Response({"document": s.allocation_out(alloc), "request": s.request_out(req)}, status=201)


class DocumentVerifyView(APIView):
    permission_classes = [roles_or_404(*CHECKERS)]

    def post(self, request, pk, doc_id):
        idempotency_key(request)
        data = _valid(s.VerifyIn, request)
        alloc, req, warnings = services.verify_document(pk, doc_id, **data)
        return Response({"document": s.allocation_out(alloc), "request": s.request_out(req), "warnings": warnings})


class DocumentRejectView(APIView):
    permission_classes = [roles_or_404(*CHECKERS)]

    def post(self, request, pk, doc_id):
        idempotency_key(request)
        alloc, req, _ = services.verify_document(pk, doc_id, result="REJECTED", comment=request.data.get("reason", ""))
        return Response({"document": s.allocation_out(alloc), "request": s.request_out(req)})


class CorrectionsView(APIView):
    """Запрос корректировки операции заявки. Утверждает и проводит директор в разделе корректировок."""
    permission_classes = [method_roles({"POST": PAYERS})]

    def post(self, request, pk):
        key = idempotency_key(request)
        data = _valid(s.CorrectionIn, request)
        adj = services.request_correction(pk, kind=data["kind"], operation_id=data["operation_id"],
                                          reason=data["reason"], idempotency_key=key)
        return Response({"adjustment_id": str(adj.pk), "number": adj.number, "status": adj.status}, status=201)


class RecognitionsView(APIView):
    permission_classes = [roles_or_404(*PAYERS)]

    def get(self, request, pk):
        rows = ExpenseRecognition.objects.filter(request=_get(pk))
        return Response({"results": [s.recognition_out(r) for r in rows]})

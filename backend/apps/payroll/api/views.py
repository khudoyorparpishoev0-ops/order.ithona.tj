from django.http import HttpResponse
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_helpers import get_or_404, idempotency_key, method_roles, roles_or_404
from apps.payroll import selectors, services
from apps.payroll.models import PayrollAdvance, PayrollSheetEvent, PayrollWithholding

MONEY = {"max_digits": 20, "decimal_places": 2}
SCHEMES = ["FIXED_MONTHLY", "DAILY_RATE", "PIECEWORK", "COMBINED"]
DEPARTMENTS = ["OFFICE", "PRODUCTION"]
STAFF = ("CEO", "ACCOUNTANT")


def money(value):
    return None if value is None else f"{value:.2f}"


def _valid(cls, request, **kw):
    ser = cls(data=request.data, **kw)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


class EmployeeIn(serializers.Serializer):
    full_name = serializers.CharField(max_length=255)
    position = serializers.CharField(max_length=255, required=False, allow_blank=True)
    department = serializers.ChoiceField(choices=DEPARTMENTS)
    pay_scheme = serializers.ChoiceField(choices=SCHEMES)
    user_id = serializers.UUIDField(required=False, allow_null=True)
    is_confidential = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)


class RateIn(serializers.Serializer):
    valid_from = serializers.DateField()
    amount = serializers.DecimalField(**MONEY)


class TimesheetLineIn(serializers.Serializer):
    employee_id = serializers.UUIDField()
    date = serializers.DateField()
    project_id = serializers.UUIDField()
    days = serializers.DecimalField(max_digits=4, decimal_places=2)


class TimesheetIn(serializers.Serializer):
    period = serializers.DateField(required=False)
    lines = TimesheetLineIn(many=True)


class CommentIn(serializers.Serializer):
    comment = serializers.CharField()


class SheetIn(serializers.Serializer):
    period = serializers.DateField()
    scope = serializers.ChoiceField(choices=DEPARTMENTS)
    confidential = serializers.BooleanField(required=False)


class LineIn(serializers.Serializer):
    bonus = serializers.DecimalField(**MONEY, required=False)
    deduction = serializers.DecimalField(**MONEY, required=False)
    deduction_kind = serializers.ChoiceField(choices=["THIRD_PARTY", "OTHER"], required=False, allow_blank=True)
    deduction_reason = serializers.CharField(required=False, allow_blank=True)


class ApproveIn(serializers.Serializer):
    allow_budget_overrun = serializers.BooleanField(required=False)


class PayoutLineIn(serializers.Serializer):
    employee_id = serializers.UUIDField()
    amount = serializers.DecimalField(**MONEY)


class PayoutIn(serializers.Serializer):
    money_account_id = serializers.UUIDField()
    paid_on = serializers.DateField(required=False)
    lines = PayoutLineIn(many=True)


class AdvanceIn(serializers.Serializer):
    employee_id = serializers.UUIDField()
    amount = serializers.DecimalField(**MONEY)
    money_account_id = serializers.UUIDField()
    paid_on = serializers.DateField(required=False)
    comment = serializers.CharField(required=False, allow_blank=True)


def employee_out(emp, role) -> dict:
    out = {"id": str(emp.pk), "full_name": emp.full_name, "position": emp.position, "department": emp.department}
    if role in STAFF:  # главный инженер ставок и способа оплаты не видит
        rate = emp.rates.first()
        out.update({"pay_scheme": emp.pay_scheme, "is_active": emp.is_active,
                    "user_id": emp.user_id and str(emp.user_id),
                    "current_rate": rate and money(rate.amount), "rate_valid_from": rate and rate.valid_from})
    if role == "CEO":
        out["is_confidential"] = emp.is_confidential
    return out


def rate_out(r) -> dict:
    return {"id": str(r.pk), "valid_from": r.valid_from, "amount": money(r.amount), "created_at": r.created_at}


class CorrectionIn(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["PAYOUT", "ACCRUAL", "WITHHOLDING"])
    payout_id = serializers.UUIDField(required=False)
    withholding_id = serializers.UUIDField(required=False)
    reason = serializers.CharField()


class TimesheetImportIn(serializers.Serializer):
    period = serializers.DateField()
    file = serializers.FileField()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
IMPORT_MAX_BYTES = 5 * 1024 * 1024


def timesheet_out(ts, with_lines=True) -> dict:
    out = {"id": str(ts.pk), "period": ts.period, "status": ts.status, "created_by": str(ts.created_by_id),
           "submitted_at": ts.submitted_at, "accepted_at": ts.accepted_at, "return_comment": ts.return_comment,
           "payroll_sheet_id": ts.sheet_id and str(ts.sheet_id)}
    if with_lines:
        out["lines"] = [{"id": str(ln.pk), "employee_id": str(ln.employee_id), "date": ln.work_date,
                         "project_id": str(ln.project_id), "days": f"{ln.days:.2f}"} for ln in ts.lines.all()]
    return out


def line_out(ln) -> dict:
    return {"id": str(ln.pk), "employee_id": str(ln.employee_id), "full_name": ln.employee.full_name,
            "pay_scheme": ln.pay_scheme, "days": f"{ln.days:.2f}", "accrued": money(ln.accrued),
            "bonus": money(ln.bonus), "deduction": money(ln.deduction), "deduction_kind": ln.deduction_kind,
            "deduction_reason": ln.deduction_reason, "advance_offset": money(ln.advance_offset),
            "to_pay": money(ln.to_pay), "paid": money(ln.paid), "debt": money(ln.debt),
            "projects": [{"project_id": str(p.project_id), "days": f"{p.days:.2f}", "amount": money(p.amount)}
                         for p in ln.projects.all()]}


def sheet_out(sheet, with_lines=True, skipped=None) -> dict:
    lines = list(sheet.lines.select_related("employee").prefetch_related("projects"))
    out = {"id": str(sheet.pk), "number": sheet.number, "period": sheet.period, "scope": sheet.scope,
           "status": sheet.status, "created_by": str(sheet.created_by_id), "submitted_at": sheet.submitted_at,
           "approved_at": sheet.approved_at, "return_comment": sheet.return_comment,
           "budget_overrun": sheet.budget_overrun, "accrual_round": sheet.accrual_round,
           "is_confidential": sheet.is_confidential, "is_preliminary": sheet.is_preliminary,
           "final_approval_blockers": (services.final_approval_blockers(sheet)
                                       if sheet.status in ("DRAFT", "SUBMITTED") else []),
           "withheld_total": money(sum((ln.withheld for ln in lines), services.ZERO)),
           "accrued_total": money(sum((ln.accrued + ln.bonus for ln in lines), services.ZERO)),
           "to_pay_total": money(sum((ln.to_pay for ln in lines), services.ZERO)),
           "paid_total": money(sum((ln.paid for ln in lines), services.ZERO)),
           "debt_total": money(sum((ln.debt for ln in lines), services.ZERO))}
    if with_lines:
        out["lines"] = [line_out(ln) for ln in lines]
    if skipped is not None:
        out["skipped"] = [{"employee_id": str(s["employee_id"]), "reason": s["reason"]} for s in skipped]
    return out


class EmployeesView(APIView):
    permission_classes = [method_roles({"GET": ("CEO", "ACCOUNTANT", "CHIEF_ENGINEER"), "POST": ("CEO",)})]

    def get(self, request):
        role = request.user.role
        qs = selectors.visible_employees().prefetch_related("rates")
        return Response({"results": [employee_out(e, role) for e in qs[:500]]})

    def post(self, request):
        emp, created = services.create_employee(_valid(EmployeeIn, request), idempotency_key(request))
        return Response(employee_out(emp, "CEO"), status=201 if created else 200)


class EmployeeDetailView(APIView):
    permission_classes = [method_roles({"GET": STAFF, "PATCH": ("CEO",)})]

    def get(self, request, pk):
        return Response(employee_out(get_or_404(selectors.visible_employees(), pk), request.user.role))

    def patch(self, request, pk):
        return Response(employee_out(services.update_employee(pk, _valid(EmployeeIn, request, partial=True)), "CEO"))


class RatesView(APIView):
    permission_classes = [method_roles({"GET": STAFF, "POST": ("CEO",)})]

    def get(self, request, pk):
        emp = get_or_404(selectors.visible_employees(), pk)
        return Response({"results": [rate_out(r) for r in emp.rates.all()]})

    def post(self, request, pk):
        idempotency_key(request)
        data = _valid(RateIn, request)
        return Response(rate_out(services.set_rate(pk, data["valid_from"], data["amount"])), status=201)


class TimesheetsView(APIView):
    permission_classes = [method_roles({"GET": ("CEO", "ACCOUNTANT", "CHIEF_ENGINEER"), "POST": ("CHIEF_ENGINEER",)})]

    def get(self, request):
        return Response({"results": [timesheet_out(t, False) for t in selectors.visible_timesheets()[:200]]})

    def post(self, request):
        data = _valid(TimesheetIn, request)
        if "period" not in data:
            raise serializers.ValidationError({"period": "Обязательное поле"})
        ts, created = services.create_timesheet(data, idempotency_key(request))
        return Response(timesheet_out(ts), status=201 if created else 200)


class TimesheetImportView(APIView):
    """Импорт табеля из Excel (multipart: period, file). Файл с ошибками не импортируется — 422 с перечнем строк."""
    permission_classes = [roles_or_404("CHIEF_ENGINEER")]
    parser_classes = [MultiPartParser]

    def post(self, request):
        key = idempotency_key(request)
        data = _valid(TimesheetImportIn, request)
        upload = data["file"]
        if upload.size > IMPORT_MAX_BYTES:
            raise services.err("file_too_large", "Файл табеля больше 5 МБ")
        ts, created = services.import_timesheet(data["period"], upload.read(), upload.name, key)
        return Response(timesheet_out(ts), status=201 if created else 200)


class TimesheetTemplateView(APIView):
    permission_classes = [roles_or_404("CHIEF_ENGINEER")]

    def get(self, request):
        resp = HttpResponse(services.timesheet_template(), content_type=XLSX)
        resp["Content-Disposition"] = 'attachment; filename="timesheet-template.xlsx"'
        return resp


class TimesheetDetailView(APIView):
    permission_classes = [method_roles({"GET": ("CEO", "ACCOUNTANT", "CHIEF_ENGINEER"), "PATCH": ("CHIEF_ENGINEER",)})]

    def get(self, request, pk):
        return Response(timesheet_out(get_or_404(selectors.visible_timesheets(), pk)))

    def patch(self, request, pk):
        return Response(timesheet_out(services.update_timesheet(pk, _valid(TimesheetIn, request)["lines"])))


class TimesheetActionView(APIView):
    permission_classes = [roles_or_404("CEO", "ACCOUNTANT", "CHIEF_ENGINEER")]

    def post(self, request, pk, action):
        idempotency_key(request)
        if action == "submit":
            ts = services.submit_timesheet(pk)
        elif action == "accept":
            ts = services.accept_timesheet(pk)
        else:
            ts = services.return_timesheet(pk, _valid(CommentIn, request)["comment"])
        return Response(timesheet_out(ts))


class SheetsView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request):
        return Response({"results": [sheet_out(s, False) for s in selectors.visible_sheets()[:200]]})

    def post(self, request):
        sheet, created, skipped = services.create_sheet(_valid(SheetIn, request), idempotency_key(request))
        return Response(sheet_out(sheet, skipped=skipped), status=201 if created else 200)


class SheetDetailView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request, pk):
        return Response(sheet_out(get_or_404(selectors.visible_sheets(), pk)))


class SheetLineView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def patch(self, request, pk, line_id):
        services.update_line(pk, line_id, _valid(LineIn, request))
        return Response(sheet_out(get_or_404(selectors.visible_sheets(), pk)))


class SheetActionView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def post(self, request, pk, action):
        idempotency_key(request)
        if action == "submit":
            sheet = services.submit_sheet(pk)
        elif action == "approve":
            sheet = services.approve_sheet(
                pk, allow_budget_overrun=_valid(ApproveIn, request).get("allow_budget_overrun", False))
        else:
            sheet = services.return_sheet(pk, _valid(CommentIn, request)["comment"])
        return Response(sheet_out(sheet))


class PayoutsView(APIView):
    permission_classes = [roles_or_404("CEO", "ACCOUNTANT", "CASHIER")]

    def post(self, request, pk):
        sheet, payouts, created = services.pay_out(pk, _valid(PayoutIn, request), idempotency_key(request))
        # Кассир ведомость не видит: в ответе только то, что он сам выплатил.
        return Response({"sheet_id": str(sheet.pk), "status": sheet.status,
                         "payouts": [{"id": str(p.pk), "employee_id": str(p.employee_id), "amount": money(p.amount),
                                      "paid_on": p.paid_on, "journal_entry_id": str(p.entry_id)} for p in payouts]},
                        status=201 if created else 200)


class CorrectionsView(APIView):
    """Запрос сторно выплаты или отмены начисления; проводит утверждение директора в /adjustments."""
    permission_classes = [roles_or_404("CEO", "ACCOUNTANT", "CASHIER")]

    def post(self, request, pk):
        key = idempotency_key(request)
        data = _valid(CorrectionIn, request)
        adj = services.request_correction(pk, kind=data["kind"], payout_id=data.get("payout_id"),
                                          withholding_id=data.get("withholding_id"),
                                          reason=data["reason"], idempotency_key=key)
        return Response({"adjustment_id": str(adj.pk), "number": adj.number, "status": adj.status}, status=201)


def advance_out(a) -> dict:
    return {"id": str(a.pk), "employee_id": str(a.employee_id), "amount": money(a.amount),
            "offset_total": money(a.offset_total), "open": money(a.amount - a.offset_total), "paid_on": a.paid_on,
            "money_account_id": str(a.money_account_id), "comment": a.comment, "journal_entry_id": str(a.entry_id)}


class AdvancesView(APIView):
    permission_classes = [roles_or_404("CEO")]

    def get(self, request):
        return Response({"results": [advance_out(a) for a in PayrollAdvance.objects.all()[:200]]})

    def post(self, request):
        adv, created = services.give_advance(_valid(AdvanceIn, request), idempotency_key(request))
        return Response(advance_out(adv), status=201 if created else 200)


class DebtsView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request):
        rows = selectors.debts()
        return Response({"results": [
            {"employee_id": str(r["employee_id"]), "full_name": r["full_name"], "debt": money(r["debt"]),
             "sheets": [{"sheet_id": str(s["sheet_id"]), "number": s["number"], "period": s["period"],
                         "debt": money(s["debt"])} for s in r["sheets"]]} for r in rows]})


class SheetRefreshView(APIView):
    """Пересчёт предварительной ведомости по текущим табелям и ставкам (№83)."""
    permission_classes = [roles_or_404(*STAFF)]

    def post(self, request, pk):
        idempotency_key(request)
        get_or_404(selectors.visible_sheets(), pk)
        return Response(sheet_out(services.refresh_sheet(pk)[0]))


class SheetHistoryView(APIView):
    """История изменений и утверждений ведомости (№83)."""
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request, pk):
        sheet = get_or_404(selectors.visible_sheets(), pk)
        return Response({"results": [
            {"id": str(e.pk), "action": e.action, "actor_id": str(e.actor_id) if e.actor_id else None,
             "data": e.data, "created_at": e.created_at}
            for e in PayrollSheetEvent.objects.filter(sheet=sheet).order_by("created_at", "pk")]})


class AccountableDebtView(APIView):
    """Долг сотрудника по подотчёту — основание для запроса удержания (№84)."""
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request, pk):
        rows = services.accountable_debt(pk)
        return Response({"employee_id": str(pk), "results": [{**r, "amount": money(r["amount"])} for r in rows],
                         "total": money(sum((r["amount"] for r in rows), services.ZERO))})


class SettingsIn(serializers.Serializer):
    withholding_limit_percent = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    reason = serializers.CharField()


def settings_out(row) -> dict:
    limit = row.withholding_limit_percent if row else None
    return {"withholding_limit_percent": None if limit is None else f"{limit:.2f}",
            "updated_by": str(row.updated_by_id) if row and row.updated_by_id else None,
            "updated_at": row.updated_at if row else None}


class PayrollSettingsView(APIView):
    permission_classes = [method_roles({"GET": STAFF, "PUT": ("CEO",)})]

    def get(self, request):
        return Response(settings_out(services.settings_row()))

    def put(self, request):
        data = _valid(SettingsIn, request)
        return Response(settings_out(services.set_withholding_limit(data["withholding_limit_percent"],
                                                                    data["reason"])))


class WithholdingIn(serializers.Serializer):
    employee_id = serializers.UUIDField()
    payment_request_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    basis = serializers.CharField()
    file_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=True)


def withholding_out(w) -> dict:
    return {"id": str(w.pk), "sheet_id": str(w.sheet_id), "employee_id": str(w.employee_id),
            "payment_request_id": str(w.payment_request_id), "amount": money(w.amount), "basis": w.basis,
            "file_ids": [str(f) for f in w.file_ids], "status": w.status, "requested_by": str(w.requested_by_id),
            "decided_by": str(w.decided_by_id) if w.decided_by_id else None, "decided_at": w.decided_at,
            "decision_comment": w.decision_comment, "journal_entry_id": str(w.entry_id) if w.entry_id else None,
            "reversal_entry_id": str(w.reversal_entry_id) if w.reversal_entry_id else None,
            "created_at": w.created_at}


class SheetWithholdingsView(APIView):
    permission_classes = [roles_or_404(*STAFF)]

    def get(self, request, pk):
        sheet = get_or_404(selectors.visible_sheets(), pk)
        return Response({"results": [withholding_out(w) for w in
                                     PayrollWithholding.objects.filter(sheet=sheet).order_by("created_at")]})

    def post(self, request, pk):
        key = idempotency_key(request)
        get_or_404(selectors.visible_sheets(), pk)
        w, created = services.request_withholding(pk, _valid(WithholdingIn, request), key)
        return Response(withholding_out(w), status=201 if created else 200)


class ReasonIn(serializers.Serializer):
    reason = serializers.CharField()


class WithholdingDecisionView(APIView):
    permission_classes = [roles_or_404("CEO")]

    def post(self, request, pk, action):
        idempotency_key(request)
        if action == "approve":
            comment = request.data.get("comment", "") if hasattr(request.data, "get") else ""
            w = services.approve_withholding(pk, comment)
        else:
            w = services.reject_withholding(pk, _valid(ReasonIn, request)["reason"])
        return Response(withholding_out(w))

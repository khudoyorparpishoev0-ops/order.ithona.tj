"""API отчётов. Отчёт, закрытый для роли, для неё не существует: 404 с тем же телом, что и неизвестный код."""
from django.http import HttpResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.identity.permissions import FullSession
from apps.ledger.api.common import step_up
from apps.reports import policies, services

from .serializers import catalogue_out, report_out

CONTENT_TYPES = {"XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 "PDF": "application/pdf"}


class Base(APIView):
    permission_classes = [FullSession]


class CatalogueView(Base):
    def get(self, request):
        return Response({"results": catalogue_out(policies.catalogue())})


class ReportView(Base):
    def get(self, request, code):
        return Response(report_out(services.build(code, request.query_params)))


class DrilldownView(Base):
    def get(self, request, code):
        return Response(report_out(services.drilldown(code, request.query_params, request.query_params.get("line"))))


class ExportView(Base):
    def post(self, request, code):
        report = policies.allowed(code)
        if report is None:
            raise services.not_found()
        if report.confidential:  # гриф «К»: нужен свежий второй фактор (REPORTS_SPEC §1.1)
            step_up(request, self)
        params = request.data.get("params") if isinstance(request.data.get("params"), dict) else {}
        content, filename, fmt = services.export(
            code, params, request.data.get("format", "XLSX"),
            company_name=request.user.company.name, user_name=request.user.full_name or request.user.email)
        response = HttpResponse(content, content_type=CONTENT_TYPES[fmt])
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "no-store"
        return response

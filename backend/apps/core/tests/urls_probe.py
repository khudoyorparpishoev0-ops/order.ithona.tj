"""Тестовый маршрут: показывает, под какой ролью БД и что видит запрос без контекста компании."""
from django.db import connection
from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import AuditEvent
from apps.core.context import current_company_id
from apps.core.models import CompanySettings, Sequence


class Probe(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        with connection.cursor() as cur:
            cur.execute("SELECT current_user, current_setting('app.company_id', true), "
                        "current_setting('app.role', true)")
            db_user, company, role = cur.fetchone()
        return Response({
            "db_user": db_user, "company": company, "role": role, "py_company": str(current_company_id() or ""),
            "sequences": Sequence.unscoped.count(), "settings": CompanySettings.unscoped.count(),
            "audit_company_events": AuditEvent.objects.filter(company__isnull=False).count(),
        })


urlpatterns = [path("probe", Probe.as_view()), path("", include("config.urls"))]

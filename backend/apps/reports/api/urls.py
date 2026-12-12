from django.urls import path

from . import views as v

urlpatterns = [
    path("reports", v.CatalogueView.as_view(), name="reports"),
    path("reports/<str:code>", v.ReportView.as_view(), name="report"),
    path("reports/<str:code>/drilldown", v.DrilldownView.as_view(), name="report-drilldown"),
    path("reports/<str:code>/exports", v.ExportView.as_view(), name="report-export"),
]

from django.urls import path

from . import views

urlpatterns = [
    path("audit/events", views.AuditEventListView.as_view(), name="audit-events"),
    path("audit/integrity", views.AuditIntegrityView.as_view(), name="audit-integrity"),
]

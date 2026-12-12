from django.urls import path

from . import views

urlpatterns = [
    path("settings/company", views.CompanySettingsView.as_view(), name="settings-company"),
    path("currencies", views.CurrencyListView.as_view(), name="currencies"),
    path("backups/status", views.BackupStatusView.as_view(), name="backups-status"),
]

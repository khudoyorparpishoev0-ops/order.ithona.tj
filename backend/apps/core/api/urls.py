from django.urls import path

from . import views

urlpatterns = [
    path("settings/company", views.CompanySettingsView.as_view(), name="settings-company"),
]

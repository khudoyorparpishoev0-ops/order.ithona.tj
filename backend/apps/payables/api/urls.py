from django.urls import path

from . import views

urlpatterns = [
    path("payables", views.PayablesView.as_view()),
    path("payables/invoices", views.InvoicesView.as_view()),
    path("payables/suppliers/<uuid:pk>", views.SupplierCardView.as_view()),
]

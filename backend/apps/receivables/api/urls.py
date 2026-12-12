from django.urls import path

from . import views

urlpatterns = [
    path("customer-receipts", views.ReceiptsView.as_view()),
    path("customer-receipts/allocation-summary", views.AllocationSummaryView.as_view()),
    path("customer-receipts/<uuid:pk>", views.ReceiptDetailView.as_view()),
    path("work-acceptances", views.AcceptancesView.as_view()),
    path("work-acceptances/<uuid:pk>", views.AcceptanceDetailView.as_view()),
    path("customer-refunds", views.CustomerRefundsView.as_view()),
    path("receivables", views.ReceivablesView.as_view()),
]

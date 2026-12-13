from django.urls import path

from . import views

urlpatterns = [
    path("director/summary", views.SummaryView.as_view()),
    path("director/operations", views.OperationsView.as_view()),
    path("director/contributions", views.CommandView.as_view(kind="contribution")),
    path("director/contribution-returns", views.CommandView.as_view(kind="contribution_return")),
    path("director/personal-expenses", views.CommandView.as_view(kind="personal_expense")),
    path("director/repayments-to-company", views.CommandView.as_view(kind="repayment_to_company")),
]

from django.urls import path

from apps.director import services

from . import views

urlpatterns = [
    path("director/summary", views.SummaryView.as_view()),
    path("director/operations", views.OperationsView.as_view()),
    path("director/contributions", views.CommandView.as_view(kind="contribution")),
    path("director/contribution-returns", views.CommandView.as_view(kind="contribution_return")),
    path("director/personal-expenses", views.CommandView.as_view(kind="personal_expense")),
    path("director/repayments-to-company", views.CommandView.as_view(kind="repayment_to_company")),
    path("director/settlements-to-director", views.CommandView.as_view(kind="settlement_to_director")),
    path("director/owner-loans", views.CommandView.as_view(kind="owner_loan")),
    path("director/owner-loan-repayments", views.CommandView.as_view(kind="owner_loan_repayment")),
    path("director/salary-accruals", views.ServiceCommandView.as_view(
        serializer=views.SalaryAccrualIn, service=services.accrue_salary)),
    path("director/salary-payouts", views.ServiceCommandView.as_view(service=services.pay_salary)),
    path("director/salary-offsets", views.ServiceCommandView.as_view(
        serializer=views.SalaryOffsetIn, service=services.offset_salary)),
    path("director/company-expense-payments", views.ServiceCommandView.as_view(
        serializer=views.CompanyExpenseIn, service=services.pay_for_company)),
]

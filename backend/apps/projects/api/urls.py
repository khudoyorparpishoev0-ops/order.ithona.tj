from django.urls import path

from . import views

urlpatterns = [
    path("projects", views.ProjectListView.as_view()),
    path("projects/lookup", views.ProjectLookupView.as_view()),
    path("projects/<uuid:pk>", views.ProjectDetailView.as_view()),
    *[path(f"projects/<uuid:pk>/{cmd}", views.ProjectCommandView.as_view(command=cmd))
      for cmd in ("activate", "suspend", "resume", "complete", "cancel")],
    path("projects/<uuid:pk>/contracts", views.ProjectContractsView.as_view()),
    path("projects/<uuid:pk>/budgets", views.ProjectBudgetsView.as_view()),
    path("projects/<uuid:pk>/budget-status", views.ProjectBudgetStatusView.as_view()),
    path("projects/<uuid:pk>/finance", views.ProjectFinanceView.as_view()),
    path("projects/<uuid:pk>/budget-overruns", views.ProjectOverrunsView.as_view()),
    path("contracts/<uuid:pk>", views.ContractDetailView.as_view()),
    path("contracts/<uuid:pk>/amendments", views.ContractAmendmentsView.as_view()),
    path("contracts/<uuid:pk>/stages", views.ContractStagesView.as_view()),
    path("budgets/<uuid:pk>", views.BudgetDetailView.as_view()),
    path("budgets/<uuid:pk>/approve", views.BudgetApproveView.as_view()),
]

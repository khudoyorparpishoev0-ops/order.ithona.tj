from django.urls import path

from . import views

urlpatterns = [
    path("expense-categories", views.CategoryListView.as_view()),
    path("expense-categories/<uuid:pk>", views.CategoryDetailView.as_view()),
    path("expense-categories/<uuid:pk>/required-documents", views.RequiredDocumentsView.as_view()),
]

urlpatterns += [
    path("admin-budget", views.AdminBudgetView.as_view()),
    path("admin-budget/versions", views.AdminBudgetVersionsView.as_view()),
    path("admin-budget/versions/<uuid:pk>", views.AdminBudgetVersionDetailView.as_view()),
    path("admin-budget/versions/<uuid:pk>/approve", views.AdminBudgetApproveView.as_view()),
    path("fixed-assets", views.FixedAssetsView.as_view()),
]

from django.urls import path

from . import views

urlpatterns = [
    path("expense-categories", views.CategoryListView.as_view()),
    path("expense-categories/<uuid:pk>", views.CategoryDetailView.as_view()),
    path("expense-categories/<uuid:pk>/required-documents", views.RequiredDocumentsView.as_view()),
]

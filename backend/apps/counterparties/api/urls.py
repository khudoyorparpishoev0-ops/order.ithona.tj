from django.urls import path

from . import views

urlpatterns = [
    path("suppliers", views.SupplierListView.as_view()),
    path("suppliers/lookup", views.SupplierLookupView.as_view()),
    path("suppliers/<uuid:pk>", views.SupplierDetailView.as_view()),
    path("customers", views.CustomerListView.as_view()),
    path("customers/<uuid:pk>", views.CustomerDetailView.as_view()),
]

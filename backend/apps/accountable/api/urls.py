from django.urls import path

from . import views

urlpatterns = [
    path("accountable/balances", views.BalancesView.as_view()),
    path("accountable/employees/<uuid:pk>", views.EmployeeView.as_view()),
    path("accountable/issues", views.IssuesView.as_view()),
    *[path(f"accountable/issues/<uuid:pk>/{cmd}", views.IssueCommandView.as_view(command=cmd))
      for cmd in ("send", "cancel", "confirm-receipt")],
    path("accountable/returns", views.ReturnsView.as_view()),
    path("accountable/returns/<uuid:pk>/confirm-receipt", views.ReturnConfirmView.as_view()),
]

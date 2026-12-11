from django.urls import path

from . import views

R = "payment-requests/<uuid:pk>"
urlpatterns = [
    path("payment-requests", views.RequestListView.as_view()),
    path(R, views.RequestDetailView.as_view()),
    *[path(f"{R}/{cmd}", views.RequestCommandView.as_view(command=cmd))
      for cmd in ("submit", "withdraw", "return", "reject", "cancel", "approve", "approve-additional", "close",
                  "assign", "reopen", "request-additional-approval", "decline-additional",
                  "submit-for-verification")],
    path(f"{R}/close-check", views.CloseCheckView.as_view()),
    path(f"{R}/print", views.PrintView.as_view()),
    path(f"{R}/payments", views.PaymentsView.as_view()),
    path(f"{R}/supplier-refunds", views.RefundsView.as_view()),
    path(f"{R}/documents", views.DocumentsView.as_view()),
    path(f"{R}/documents/<uuid:doc_id>/verify", views.DocumentVerifyView.as_view()),
    path(f"{R}/documents/<uuid:doc_id>/reject", views.DocumentRejectView.as_view()),
    path(f"{R}/corrections", views.CorrectionsView.as_view()),
    path(f"{R}/expense-recognitions", views.RecognitionsView.as_view()),
]

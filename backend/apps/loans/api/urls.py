from django.urls import path

from . import views

urlpatterns = [
    path("loans", views.LoansView.as_view()),
    path("loans/<uuid:pk>", views.LoanDetailView.as_view()),
    path("loans/<uuid:pk>/schedule", views.LoanScheduleView.as_view()),
    path("loans/<uuid:pk>/interest-preview", views.InterestPreviewView.as_view()),
    path("loans/<uuid:pk>/drawdowns", views.LoanCommandView.as_view(), {"command": "drawdowns"}),
    path("loans/<uuid:pk>/interest-accruals", views.LoanCommandView.as_view(), {"command": "interest-accruals"}),
    path("loans/<uuid:pk>/repayments", views.LoanCommandView.as_view(), {"command": "repayments"}),
]

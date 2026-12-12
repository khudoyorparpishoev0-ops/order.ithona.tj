from django.urls import path

from . import views

urlpatterns = [
    path("recurring-schedules", views.SchedulesView.as_view()),
    path("recurring-schedules/<uuid:pk>", views.ScheduleDetailView.as_view()),
    path("recurring-schedules/<uuid:pk>/approve", views.ScheduleActionView.as_view(), {"action": "approve"}),
    path("recurring-schedules/<uuid:pk>/suspend", views.ScheduleActionView.as_view(), {"action": "suspend"}),
    path("recurring-schedules/<uuid:pk>/resume", views.ScheduleActionView.as_view(), {"action": "resume"}),
    path("recurring-schedules/<uuid:pk>/terminate", views.ScheduleActionView.as_view(), {"action": "terminate"}),
    path("recurring-schedules/<uuid:pk>/occurrences", views.OccurrencesView.as_view()),
    path("recurring-occurrences/<uuid:pk>/amount", views.OccurrenceAmountView.as_view()),
]

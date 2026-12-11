from django.urls import path

from . import views as v

urlpatterns = [
    path("periods", v.PeriodsView.as_view(), name="periods"),
    path("periods/close-check", v.PeriodCloseCheckView.as_view(), name="period-close-check"),
    path("periods/close", v.PeriodCloseView.as_view(), name="period-close"),
    path("periods/<uuid:pk>/reopen", v.PeriodReopenView.as_view(), name="period-reopen"),
    path("history/opening-source", v.OpeningSourceView.as_view(), name="opening-source"),
]

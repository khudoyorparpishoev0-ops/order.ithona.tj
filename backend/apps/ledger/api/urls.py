from django.urls import path

from . import views as v

urlpatterns = [
    path("journal-entries", v.JournalView.as_view(), name="journal-entries"),
    path("journal-entries/<uuid:pk>", v.JournalEntryView.as_view(), name="journal-entry"),
    path("chart-of-accounts", v.ChartOfAccountsView.as_view(), name="chart-of-accounts"),
    path("trial-balance", v.TrialBalanceView.as_view(), name="trial-balance"),
    path("periods", v.PeriodsView.as_view(), name="periods"),
    path("periods/close-check", v.PeriodCloseCheckView.as_view(), name="period-close-check"),
    path("periods/close", v.PeriodCloseView.as_view(), name="period-close"),
    path("periods/<uuid:pk>/reopen", v.PeriodReopenView.as_view(), name="period-reopen"),
    path("history/opening-source", v.OpeningSourceView.as_view(), name="opening-source"),
    path("history/switch-opening-source", v.SwitchOpeningSourceView.as_view(), name="switch-opening-source"),
    path("history/summary", v.HistorySummaryView.as_view(), name="history-summary"),
    path("history/provisional-balances", v.ProvisionalBalancesView.as_view(), name="history-provisional-balances"),
    path("history/reconciliation", v.HistoryReconciliationView.as_view(), name="history-reconciliation"),
    path("history/reconciliation/approve", v.HistoryReconciliationApproveView.as_view(),
         name="history-reconciliation-approve"),
]

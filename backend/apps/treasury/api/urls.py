from django.urls import path

from . import views as v

urlpatterns = [
    path("money-accounts", v.MoneyAccountsView.as_view(), name="money-accounts"),
    path("money-accounts/<uuid:pk>", v.MoneyAccountView.as_view(), name="money-account"),
    path("money-accounts/<uuid:pk>/operations", v.MoneyAccountOperationsView.as_view(), name="money-account-ops"),
    path("money-accounts/<uuid:pk>/opening-balance", v.OpeningBalanceView.as_view(), name="money-account-opening"),
    path("money-accounts/<uuid:pk>/deactivate", v.MoneyAccountActiveView.as_view(active=False),
         name="money-account-deactivate"),
    path("money-accounts/<uuid:pk>/activate", v.MoneyAccountActiveView.as_view(active=True),
         name="money-account-activate"),
    path("treasury/summary", v.TreasurySummaryView.as_view(), name="treasury-summary"),
    path("reservations", v.ReservationsView.as_view(), name="reservations"),
    path("transfers", v.TransfersView.as_view(), name="transfers"),
    path("transfers/instant", v.TransferInstantView.as_view(), name="transfer-instant"),
    path("transfers/<uuid:pk>", v.TransferView.as_view(), name="transfer"),
    path("transfers/<uuid:pk>/send", v.TransferSendView.as_view(), name="transfer-send"),
    path("transfers/<uuid:pk>/confirm-receipt", v.TransferConfirmView.as_view(), name="transfer-confirm"),
    path("transfers/<uuid:pk>/report-discrepancy", v.TransferDiscrepancyView.as_view(), name="transfer-disc"),
    path("transfers/<uuid:pk>/resolve-discrepancy", v.TransferResolveView.as_view(), name="transfer-resolve"),
    path("transfers/<uuid:pk>/cancel", v.TransferCancelView.as_view(), name="transfer-cancel"),
    path("cash-reconciliations", v.ReconciliationsView.as_view(), name="cash-reconciliations"),
    path("cash-reconciliations/preview", v.ReconciliationPreviewView.as_view(), name="cash-reconciliation-preview"),
    path("cash-reconciliations/<uuid:pk>/explain", v.ReconciliationExplainView.as_view(),
         name="cash-reconciliation-explain"),
    path("cash-reconciliations/<uuid:pk>/request-adjustment", v.ReconciliationAdjustmentView.as_view(),
         name="cash-reconciliation-adjustment"),
    path("fx-exchanges", v.FxExchangesView.as_view(), name="fx-exchanges"),
    path("fx-exchanges/quote", v.FxQuoteView.as_view(), name="fx-exchange-quote"),
]

from django.urls import path

from . import views

urlpatterns = [
    path("employees", views.EmployeesView.as_view()),
    path("employees/<uuid:pk>", views.EmployeeDetailView.as_view()),
    path("employees/<uuid:pk>/rates", views.RatesView.as_view()),
    path("timesheets", views.TimesheetsView.as_view()),
    path("timesheets/import", views.TimesheetImportView.as_view()),
    path("timesheets/import-template", views.TimesheetTemplateView.as_view()),
    path("timesheets/<uuid:pk>", views.TimesheetDetailView.as_view()),
    path("timesheets/<uuid:pk>/submit", views.TimesheetActionView.as_view(), {"action": "submit"}),
    path("timesheets/<uuid:pk>/return", views.TimesheetActionView.as_view(), {"action": "return"}),
    path("timesheets/<uuid:pk>/accept", views.TimesheetActionView.as_view(), {"action": "accept"}),
    path("payroll-sheets", views.SheetsView.as_view()),
    path("payroll-sheets/<uuid:pk>", views.SheetDetailView.as_view()),
    path("payroll-sheets/<uuid:pk>/lines/<uuid:line_id>", views.SheetLineView.as_view()),
    path("payroll-sheets/<uuid:pk>/submit", views.SheetActionView.as_view(), {"action": "submit"}),
    path("payroll-sheets/<uuid:pk>/approve", views.SheetActionView.as_view(), {"action": "approve"}),
    path("payroll-sheets/<uuid:pk>/return", views.SheetActionView.as_view(), {"action": "return"}),
    path("payroll-sheets/<uuid:pk>/payouts", views.PayoutsView.as_view()),
    path("payroll-sheets/<uuid:pk>/corrections", views.CorrectionsView.as_view()),
    path("payroll-sheets/<uuid:pk>/refresh", views.SheetRefreshView.as_view()),
    path("payroll-sheets/<uuid:pk>/history", views.SheetHistoryView.as_view()),
    path("payroll-sheets/<uuid:pk>/withholdings", views.SheetWithholdingsView.as_view()),
    path("payroll-withholdings/<uuid:pk>/approve", views.WithholdingDecisionView.as_view(), {"action": "approve"}),
    path("payroll-withholdings/<uuid:pk>/reject", views.WithholdingDecisionView.as_view(), {"action": "reject"}),
    path("employees/<uuid:pk>/accountable-debt", views.AccountableDebtView.as_view()),
    path("payroll-settings", views.PayrollSettingsView.as_view()),
    path("salary-advances", views.AdvancesView.as_view()),
    path("payroll/debts", views.DebtsView.as_view()),
]

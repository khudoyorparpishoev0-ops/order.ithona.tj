from django.apps import AppConfig


class PayrollConfig(AppConfig):
    name = "apps.payroll"
    label = "payroll"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.ledger import hooks as ledger_hooks
        from apps.projects import services as project_services

        from . import selectors

        # Начисленная производственная зарплата (5020) занимает статью бюджета LABOR (решение директора №8).
        project_services.register_extra_occupancy_provider(selectors.labor_occupancy)
        # Проводки зарплаты меняют ведомость и аванс; общее сторно развело бы их с книгой.
        ledger_hooks.register_reversal_guard(selectors.reversal_guard)

from django.apps import AppConfig


class ReceivablesConfig(AppConfig):
    name = "apps.receivables"
    label = "receivables"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.projects import services as project_services

        from . import selectors

        # Договор с операциями (поступления, приёмки) не правится — только допсоглашением.
        project_services.register_contract_operations_check(selectors.contract_has_operations)
        from apps.ledger import hooks as ledger_hooks

        ledger_hooks.register_reversal_guard(selectors.reversal_guard)
